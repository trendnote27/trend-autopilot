"""
실행 명령
  python -m autopilot.main collect        # 소식 수집 → 텔레그램으로 후보 전송 (매일 아침)
  python -m autopilot.main poll           # 텔레그램 버튼/명령 처리 (15분마다)
  python -m autopilot.main check          # 키·연결 상태 점검 (처음 설정할 때)
  python -m autopilot.main refresh-token  # 인스타 토큰 연장 (매주)
  python -m autopilot.main demo           # 예시 원고로 카드·네이버 꾸러미 만들어보기 (키 불필요)
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import shutil
import sys
import time
import traceback
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from . import cards, collect, naver, sources, state as st, writer
from .config import OUTPUT, ROOT, Config, load

HELP = """<b>트렌드 오토파일럿 사용법</b>

매일 아침 후보가 오면 버튼을 눌러주세요.
✍️ 단독 포스트 — 이 소식 하나로 블로그 원고 + 카드뉴스 생성
🧺 모음함 — 담아뒀다가 여러 개를 한 포스트로 (예: 이번 주 팝업 일정)
패스 — 다시 추천하지 않음

<b>명령어</b>
/모음 [요청사항] — 모음함 소식으로 모음 포스트 만들기
   예) /모음 이번 주 성수 팝업 일정으로
/모음함 — 담아둔 소식 보기
/비우기 — 모음함 비우기
/수집 — 지금 바로 새 소식 찾기
/상태 — 인스타 발행 한도 확인

<b>직접 주제 던지기</b> (SNS 보다가 쓰고 싶은 게 생겼을 때)
💬 키워드 — 그냥 보내면 관련 기사를 찾아서 원고를 만들어요
   예) 두바이 쫀득쿠키
   예) 스타벅스 크리스마스 MD
       카드는 5장 이내로  ← 둘째 줄부터는 요청사항
🖼 캡처 — SNS 화면 캡처를 보내면 내용을 읽고 관련 기사까지 찾아서 만들어요 (사진 설명에 메모 가능)
🔗 링크 — 기사·공식 페이지 주소를 보내면 그 내용으로 만들어요
   (인스타·틱톡 링크는 내용을 읽을 수 없어서 캡처나 키워드로 보내주세요)

⏱ 버튼·명령은 최대 15분 안에 처리돼요 (무료 서버가 15분마다 확인)."""


def _tz(cfg: Config) -> ZoneInfo:
    return ZoneInfo(cfg.get("timezone", "Asia/Seoul"))


def _fmt_date(cfg: Config, ts: float) -> str:
    return datetime.fromtimestamp(ts, _tz(cfg)).strftime("%m/%d %H:%M") if ts else ""


# ── 수집 ──────────────────────────────────────────────

def cmd_collect(cfg: Config, state: dict, tg=None) -> None:
    from .telegram import Telegram
    tg = tg or Telegram(cfg)
    picked = collect.run(cfg, state)
    st.save(state)
    today = datetime.now(_tz(cfg)).strftime("%m월 %d일")
    if not picked:
        tg.send(f"☀️ {today} — 오늘은 새 후보가 없어요. 직접 찾은 링크를 보내주셔도 돼요!")
        return
    tg.send(f"☀️ <b>{today} 오늘의 후보 {len(picked)}개</b>\n쓸 만한 것만 골라주세요. (처리까지 최대 15분)")
    for c in picked:
        emoji = collect.CATEGORY_EMOJI.get(c["category"], "📰")
        label = collect.CATEGORY_LABEL.get(c["category"], "")
        brands = " · ".join(c["brands"][:3])
        text = (f"{emoji} <b>[{label}]</b> {html.escape(brands)}\n{html.escape(c['title'])}\n"
                f"<i>{html.escape(c.get('source') or c['origin'])} · {_fmt_date(cfg, c['published'])}</i>\n"
                f"<a href=\"{html.escape(c['link'])}\">원문 보기</a>")
        tg.send(text, [[("✍️ 단독 포스트", f"s:{c['id']}"), ("🧺 모음함", f"b:{c['id']}"), ("패스", f"k:{c['id']}")]])


# ── 원고 생성 ─────────────────────────────────────────

def produce(cfg: Config, state: dict, tg, cand_ids: list[str], mode: str = "single", extra: str = "") -> str | None:
    cands = [state["candidates"][c] for c in cand_ids if c in state["candidates"]]
    if not cands:
        tg.send("⚠️ 해당 소식을 찾지 못했어요 (오래되어 정리됐을 수 있어요).")
        return None
    tg.send(f"✍️ 원고 작성 중… ({len(cands)}개 소식)")
    materials = []
    for c in cands:
        text = c.get("text") or (sources.fetch_article(c["link"]) if c.get("link") else "")
        materials.append({**c, "text": text})
    post = writer.generate(cfg, materials, mode=mode, extra=extra)
    # 출처는 실제 주소가 있는 것만 (SNS 캡처는 출처 링크 없음)
    post["sources"] = [s for s in post.get("sources") or [] if s.get("url", "").startswith("http")]
    if not post["sources"]:
        post["sources"] = [{"title": c.get("source") or c["title"][:30], "url": c["link"]}
                           for c in cands if c.get("link", "").startswith("http")]
    return finalize(cfg, state, tg, post, cand_ids, mode)


def _add_candidate(state: dict, title: str, link: str = "", source: str = "", text: str = "",
                   origin: str = "manual", published: float | None = None) -> str:
    cid = hashlib.sha1(f"{title}{link}{time.time()}".encode()).hexdigest()[:6]
    state["candidates"][cid] = {"id": cid, "title": title, "link": link, "source": source,
                                "published": published or time.time(), "summary": "", "origin": origin,
                                "category": "", "brands": [], "found_at": time.time(),
                                "status": origin, "text": text}
    return cid


def topic_post(cfg: Config, state: dict, tg, keyword: str, extra: str = "",
               facts: list[str] | None = None) -> str | None:
    """키워드(또는 캡처에서 읽은 주제)로 관련 기사를 찾아 원고를 만듭니다."""
    tg.send(f"🔎 '{html.escape(keyword)}' 관련 소식을 찾는 중…")
    items = collect.research(cfg, keyword)
    ids = []
    if facts:
        ids.append(_add_candidate(state, f"SNS 캡처: {keyword}", source="사용자가 보낸 SNS 캡처",
                                  text="캡처에서 읽은 정보:\n" + "\n".join(f"- {f}" for f in facts),
                                  origin="screenshot"))
    for it in items:
        ids.append(_add_candidate(state, it.title, it.link, it.source, origin="topic", published=it.published))
    if not items:
        if not facts:
            tg.send("😥 최근 2주 안에 관련 기사를 찾지 못했어요.\n"
                    "검색어를 바꿔 보시거나(브랜드명 넣기), 기사·공식 페이지 링크나 캡처를 보내주세요.\n"
                    "근거 자료 없이 쓰면 가격·기간을 지어낼 수 있어서 만들지 않았어요.")
            return None
        tg.send("관련 기사는 못 찾아서 캡처 내용만으로 만들게요. 사실 확인을 꼭 해주세요!")
    else:
        lines = "\n".join(f"• {html.escape(it.title)} ({html.escape(it.source)})" for it in items)
        tg.send(f"📚 참고할 자료 {len(items)}개를 찾았어요\n{lines}")
    req = f"주제: {keyword}" + (f"\n{extra}" if extra else "")
    return produce(cfg, state, tg, ids, mode="topic", extra=req)


def screenshot_post(cfg: Config, state: dict, tg, file_id: str, media_type: str, note: str) -> str | None:
    tg.send("🖼 캡처를 읽는 중…")
    image = tg.download(file_id)
    info = writer.read_screenshot(cfg, image, media_type, note)
    kw = (info.get("keyword") or "").strip()
    if not kw:
        tg.send("캡처에서 주제를 찾지 못했어요. 사진 설명에 키워드를 함께 적어 보내주세요.")
        return None
    tg.send(f"캡처 주제: <b>{html.escape(info.get('topic') or kw)}</b>")
    return topic_post(cfg, state, tg, kw, extra=note, facts=[str(f) for f in info.get("facts") or []])


def finalize(cfg: Config, state: dict, tg, post: dict, cand_ids: list[str], mode: str, demo: bool = False) -> str:
    now = time.time()
    pid = hashlib.sha1(f"{cand_ids}{now}".encode()).hexdigest()[:6]
    day = datetime.now(_tz(cfg)).strftime("%Y-%m-%d")
    out_dir = OUTPUT / ("demo" if demo else f"{day}-{pid}")
    if out_dir.exists():
        shutil.rmtree(out_dir)
    names = sorted({s.get("title", "") for s in post.get("sources", []) if s.get("title")})
    source_note = ("출처: " + ", ".join(names))[:70] if names else ""
    images = cards.render(post["cards"], post.get("category", "food"), out_dir,
                          handle=cfg.get("cards.handle", ""), source_note=source_note,
                          width=int(cfg.get("cards.width", 1080)), height=int(cfg.get("cards.height", 1350)),
                          max_slides=int(cfg.get("cards.max_slides", 10)))
    zpath = naver.build(post, images, out_dir, footer=cfg.get("blog.footer", ""))
    (out_dir / "post.json").write_text(json.dumps(post, ensure_ascii=False, indent=1), encoding="utf-8")

    caption = post.get("instagram_caption", "")
    max_tags = int(cfg.get("instagram.hashtags_max", 15))
    tags = re.findall(r"#\S+", caption)
    if len(tags) > max_tags:  # 해시태그가 너무 많으면 뒤에서부터 정리
        for t in tags[max_tags:]:
            caption = caption.replace(t, "", 1)
        caption = re.sub(r"[ \t]+\n", "\n", caption).rstrip()

    state["posts"][pid] = {
        "id": pid, "mode": mode, "cand_ids": cand_ids, "created_at": now, "status": "draft",
        "title": post["blog"].get("title", ""), "dir": str(out_dir.relative_to(ROOT)),
        "images": [str(p.relative_to(ROOT)) for p in images], "caption": caption,
    }
    for c in cand_ids:
        if c in state["candidates"]:
            state["candidates"][c]["status"] = "drafted"
    if tg is None:
        return pid

    tg.send_photos(images, caption=f"🖼 카드뉴스 미리보기\n{post['blog'].get('title', '')}")
    tg.send_file(zpath, caption="📝 네이버 원고 꾸러미 — PC에서 압축을 풀고 naver_post.html을 열어 복사·붙여넣기 하세요")
    checks = "\n".join(f"□ {html.escape(c)}" for c in post.get("check_items", [])[:8]) or "(없음)"
    tg.send(f"<b>발행 전 확인할 항목</b>\n{checks}\n\n<b>인스타 캡션</b>\n{html.escape(caption[:700])}",
            [[("📤 인스타 발행", f"p:{pid}")], [("🔄 다시 쓰기", f"r:{pid}"), ("🗑 폐기", f"x:{pid}")]])
    return pid


def publish(cfg: Config, state: dict, tg, pid: str) -> None:
    from .instagram import Instagram, check_public
    p = state["posts"].get(pid)
    if not p or p["status"] == "discarded":
        tg.send("⚠️ 이 원고를 찾지 못했어요.")
        return
    if p["status"] == "published":
        tg.send(f"이미 발행했어요: {p.get('permalink', '')}")
        return
    base = cfg.image_base_url()
    if not base:
        tg.send("⚠️ 이미지 공개 주소를 알 수 없어요. settings.yaml의 instagram.image_base_url을 확인해 주세요.")
        return
    urls = [f"{base}/{rel}" for rel in p["images"]]
    bad = check_public(urls[:1])
    if bad:
        tg.send("⚠️ 이미지가 아직 공개 주소에 올라가지 않았어요. 15분 뒤 다시 눌러주세요.\n" + bad[0])
        return
    tg.send("📤 인스타그램에 올리는 중…")
    link = Instagram(cfg).publish_carousel(urls, p["caption"])
    p["status"] = "published"
    p["permalink"] = link
    tg.send(f"✅ 인스타 발행 완료!\n{link}\n\n네이버 블로그는 원고 꾸러미로 직접 올려주세요 🙌")


# ── 텔레그램 처리 ─────────────────────────────────────

def handle_callback(cfg: Config, state: dict, tg, cq: dict) -> None:
    data = cq.get("data", "")
    msg_id = cq.get("message", {}).get("message_id")
    action, _, ident = data.partition(":")
    tg.answer(cq["id"], "접수했어요!")
    if action == "s":
        tg.clear_buttons(msg_id, "✍️ 단독 포스트로 작성할게요")
        produce(cfg, state, tg, [ident])
    elif action == "b":
        if ident not in state["basket"]:
            state["basket"].append(ident)
        if ident in state["candidates"]:
            state["candidates"][ident]["status"] = "basket"
        tg.clear_buttons(msg_id, f"🧺 모음함에 담았어요 (지금 {len(state['basket'])}개). /모음 으로 묶어서 만들 수 있어요")
    elif action == "k":
        if ident in state["candidates"]:
            state["candidates"][ident]["status"] = "skipped"
        tg.clear_buttons(msg_id)
    elif action == "p":
        tg.clear_buttons(msg_id)
        publish(cfg, state, tg, ident)
    elif action == "r":
        p = state["posts"].get(ident)
        if p:
            tg.clear_buttons(msg_id, "🔄 다른 구성으로 다시 쓸게요")
            p["status"] = "discarded"
            produce(cfg, state, tg, p["cand_ids"], p["mode"], extra="이전 원고와 다른 제목·구성·표현으로 새로 써주세요.")
    elif action == "x":
        p = state["posts"].get(ident)
        if p:
            p["status"] = "discarded"
            shutil.rmtree(ROOT / p["dir"], ignore_errors=True)
        tg.clear_buttons(msg_id, "🗑 폐기했어요")


SNS_HOSTS = ("instagram.com", "tiktok.com", "threads.net", "threads.com", "x.com", "twitter.com",
             "facebook.com", "youtube.com/shorts")


def handle_message(cfg: Config, state: dict, tg, msg: dict) -> None:
    # 🖼 사진(캡처)으로 보낸 경우
    note = (msg.get("caption") or "").strip()
    if msg.get("photo"):
        best = max(msg["photo"], key=lambda p: p.get("file_size", 0) or p.get("width", 0))
        screenshot_post(cfg, state, tg, best["file_id"], "image/jpeg", note)
        return
    doc = msg.get("document") or {}
    if doc.get("mime_type", "") in ("image/jpeg", "image/png", "image/webp", "image/gif"):
        screenshot_post(cfg, state, tg, doc["file_id"], doc["mime_type"], note)
        return

    text = (msg.get("text") or "").strip()
    if not text:
        return
    cmd, _, rest = text.partition(" ")
    cmd = cmd.split("@")[0]
    if cmd in ("/start", "/도움말", "/help"):
        tg.send(HELP)
    elif cmd in ("/모음", "/roundup"):
        if len(state["basket"]) < 2:
            tg.send(f"모음함에 2개 이상 담아주세요. (지금 {len(state['basket'])}개)")
            return
        ids = list(state["basket"])
        pid = produce(cfg, state, tg, ids, mode="roundup", extra=rest.strip())
        if pid:
            state["basket"] = []
    elif cmd in ("/모음함", "/basket"):
        items = [state["candidates"].get(i) for i in state["basket"]]
        lines = [f"• {html.escape(c['title'])}" for c in items if c]
        tg.send("🧺 <b>모음함</b>\n" + ("\n".join(lines) if lines else "(비어 있어요)"))
    elif cmd in ("/비우기", "/clear"):
        state["basket"] = []
        tg.send("🧺 모음함을 비웠어요")
    elif cmd in ("/수집", "/collect"):
        cmd_collect(cfg, state, tg)
    elif cmd in ("/상태", "/status"):
        from .instagram import Instagram
        try:
            tg.send(f"인스타 발행 한도: <code>{html.escape(json.dumps(Instagram(cfg).quota(), ensure_ascii=False))}</code>")
        except Exception as e:
            tg.send(f"⚠️ {html.escape(str(e))}")
    elif cmd.startswith("/"):
        tg.send("모르는 명령이에요. /도움말 을 입력해 보세요.")
    else:
        m = re.search(r"https?://\S+", text)
        if m:
            url = m.group(0)
            extra = text.replace(url, "").strip()
            is_sns = any(h in url for h in SNS_HOSTS)
            body = "" if is_sns else sources.fetch_article(url)
            if len(body) < 200:
                # 로그인이 필요한 SNS 링크 등 내용을 못 읽은 경우 → 같이 적은 말을 키워드로 사용
                if extra:
                    topic_post(cfg, state, tg, extra.splitlines()[0], "\n".join(extra.splitlines()[1:]))
                else:
                    tg.send("🔒 이 링크는 내용을 읽을 수 없어요 (SNS는 로그인이 필요해서요).\n"
                            "화면을 캡처해서 보내주시거나, 링크 뒤에 키워드를 같이 적어주세요.")
                return
            cid = _add_candidate(state, extra[:60] or body[:60], url, text=body)
            produce(cfg, state, tg, [cid], extra=extra)
            return
        # 💬 그냥 글자만 보낸 경우 → 첫 줄은 키워드, 둘째 줄부터는 요청사항
        lines = text.splitlines()
        keyword = lines[0].strip()
        if len(keyword) < 2 or len(keyword) > 60:
            tg.send("키워드는 2~60자로 보내주세요. 예) 두바이 쫀득쿠키")
            return
        topic_post(cfg, state, tg, keyword, "\n".join(lines[1:]).strip())


def cmd_poll(cfg: Config, state: dict) -> None:
    from .telegram import Telegram
    tg = Telegram(cfg)
    ups = tg.updates(int(state.get("tg_offset", 0)))
    print(f"텔레그램 업데이트 {len(ups)}건")
    for u in ups:
        state["tg_offset"] = u["update_id"] + 1
        try:
            if "callback_query" in u:
                cq = u["callback_query"]
                if str(cq.get("message", {}).get("chat", {}).get("id")) != tg.chat_id:
                    continue  # 내 채팅방이 아닌 곳의 요청은 무시
                handle_callback(cfg, state, tg, cq)
            elif "message" in u:
                if str(u["message"].get("chat", {}).get("id")) != tg.chat_id:
                    continue
                handle_message(cfg, state, tg, u["message"])
        except Exception as e:
            traceback.print_exc()
            tg.send(f"⚠️ 처리 중 오류가 났어요: {html.escape(str(e)[:300])}")
        finally:
            st.save(state)  # 하나 처리할 때마다 저장 (중간에 실패해도 중복 처리 방지)


# ── 관리 명령 ─────────────────────────────────────────

def cleanup_outputs(days: int = 30) -> None:
    """발행이 끝난 오래된 이미지 폴더를 지워 저장소 용량을 관리합니다."""
    if not OUTPUT.exists():
        return
    cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    for d in OUTPUT.iterdir():
        if d.is_dir() and re.match(r"\d{4}-\d{2}-\d{2}-", d.name) and d.name[:10] < cutoff:
            shutil.rmtree(d, ignore_errors=True)


def cmd_check(cfg: Config) -> None:
    s = cfg.secrets
    print("· Claude API 키:", "OK" if s.anthropic_key else "없음")
    print("· 텔레그램:", "OK" if s.telegram_token and s.telegram_chat_id else "없음")
    print("· 인스타:", "OK" if s.ig_user_id and s.ig_token else "없음")
    print("· 이미지 공개 주소:", cfg.image_base_url() or "(없음)")
    if s.telegram_token and s.telegram_chat_id:
        from .telegram import Telegram
        Telegram(cfg).send("✅ 연결 확인! 트렌드 오토파일럿이 이 채팅방으로 알림을 보낼게요.\n/도움말 로 사용법을 볼 수 있어요.")
    if s.ig_user_id and s.ig_token:
        from .instagram import Instagram
        print("· 인스타 발행 한도:", Instagram(cfg).quota())


def cmd_refresh(cfg: Config) -> None:
    from .instagram import Instagram
    from .telegram import Telegram
    res = Instagram(cfg).refresh_token()
    tg = Telegram(cfg)
    if "access_token" not in res:
        tg.send(f"⚠️ 인스타 토큰 연장 실패: {html.escape(json.dumps(res, ensure_ascii=False)[:300])}\n"
                "README의 '인스타 토큰 다시 받기'를 따라 새로 발급해 주세요.")
        return
    days = int(res.get("expires_in", 0)) // 86400
    if res["access_token"] != cfg.secrets.ig_token:
        tg.send("🔑 인스타 토큰이 새로 발급됐어요. GitHub → Settings → Secrets → IG_ACCESS_TOKEN 값을 아래로 바꿔주세요.\n"
                f"<code>{html.escape(res['access_token'])}</code>\n(이 메시지는 바꾼 뒤 삭제해 주세요)")
    else:
        print(f"인스타 토큰 연장 완료 ({days}일 남음)")


def cmd_demo(cfg: Config, state: dict) -> None:
    from .sample import SAMPLE_POST
    pid = finalize(cfg, state, None, json.loads(json.dumps(SAMPLE_POST)), [], "single", demo=True)
    state["posts"].pop(pid, None)
    print(f"예시 결과물: {OUTPUT / 'demo'}")


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "help"
    cfg = load()
    state = st.load()
    if cmd == "collect":
        cmd_collect(cfg, state)
    elif cmd == "poll":
        cmd_poll(cfg, state)
        cleanup_outputs()
    elif cmd == "check":
        cmd_check(cfg)
    elif cmd == "refresh-token":
        cmd_refresh(cfg)
    elif cmd == "demo":
        cmd_demo(cfg, state)
        return  # 데모는 상태 파일을 바꾸지 않음
    else:
        print(__doc__)
        return
    st.save(state)


if __name__ == "__main__":
    main()
