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

HELP = """<b>tipoff 트렌드 오토파일럿 사용법</b>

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

<b>직접 주제 던지기</b>
💬 키워드 — 그냥 보내면 관련 기사를 찾아서 원고를 만들어요 (둘째 줄부터는 요청사항)
🖼 캡처 1장 — SNS 캡처를 보내면 내용을 읽고 관련 기사까지 찾아서 만들어요
🔗 링크 — 기사·공식 페이지 주소를 보내면 그 내용으로 만들어요

<b>📸 카드에 공식 이미지 넣기</b>
방금 받은 원고에 사진을 넣고 싶으면, 사진을 보내면서 설명에 <b>카드 번호</b>와 <b>출처</b>를 적어주세요.
   예) 1 @brand_official  ← 1번 = 표지
   예) 2 OO 공식 홈페이지
여러 장을 한 번에 보내면 적은 번호부터 차례로 들어가요.

<b>📷 직접 다녀온 후기</b>
사진 여러 장(최대 8장)을 한 번에 보내면서 설명 첫 단어를 <b>후기</b>로 적고 내용을 쓰세요.
   예) 후기 성수 OO팝업 다녀옴! 대기 30분, 굿즈 귀여움...
글이 길면 사진 설명엔 '후기'만 적고, 바로 이어서 글을 따로 보내도 돼요.
→ 카드 이미지와 캡션을 만들어 드려요. 인스타에는 직접 올려주세요.

⏱ 버튼·메시지는 최대 15분 안에 처리돼요 (무료 서버가 15분마다 확인)."""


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
    if mode in ("single", "roundup"):
        materials += _supplement(cfg, cands)
    try:
        post = writer.generate(cfg, materials, mode=mode, extra=extra)
    except writer.CannotWrite as e:
        tg.send(f"🙅 이 자료로는 원고를 만들지 않았어요.\n이유: {html.escape(str(e))}\n\n"
                "다른 키워드(브랜드명 + 신메뉴/팝업 등)나 기사 링크로 다시 보내주세요.")
        return None
    # 브랜드 공식 페이지(감시 목록)에서 온 소식이면 그 페이지 대표 이미지를 표지에 사용. 뉴스 기사 사진은 쓰지 않아요.
    photos = {}
    for c in cands:
        if c.get("origin") == "watch" and c.get("link"):
            img = sources.og_image(c["link"])
            if img:
                brand = (c.get("brands") or [c.get("source", "")])[0]
                photos["cover"] = (img, f"{brand} 공식 홈페이지".strip())
                break
    # 출처는 실제 주소가 있는 것만 (SNS 캡처는 출처 링크 없음)
    post["sources"] = [s for s in post.get("sources") or [] if s.get("url", "").startswith("http")]
    if not post["sources"]:
        post["sources"] = [{"title": c.get("source") or c["title"][:30], "url": c["link"]}
                           for c in cands if c.get("link", "").startswith("http")]
    return finalize(cfg, state, tg, post, cand_ids, mode, photos=photos)


def _search_query(c: dict) -> str:
    """후보 제목에서 검색어를 만듭니다. 예) '[할인] 올리브영 헉슬리, 몬치치와 2차 콜라보' → '헉슬리 몬치치 2차 콜라보 올리브영'"""
    title = re.sub(r"\[[^\]]*\]|\([^)]*\)|<[^>]*>", " ", c.get("title", ""))
    title = re.sub(r"[^0-9A-Za-z가-힣\s]", " ", title)
    words = [w for w in title.split() if len(w) > 1][:6]
    for b in c.get("brands") or []:
        if b not in words:
            words.append(b)
    return " ".join(words[:7])


def _supplement(cfg: Config, cands: list[dict], per: int = 3) -> list[dict]:
    """기사 하나엔 세부 정보(가격·기간 등)가 없는 경우가 많아서, 같은 소식을 다룬 다른 기사를 더 찾아 붙입니다."""
    out, used = [], {c.get("link") for c in cands}
    for c in cands[:3]:
        q = _search_query(c)
        if not q:
            continue
        try:
            found = collect.research(cfg, q, days=21, limit=per + 2)
        except Exception as e:
            print(f"  ! 보충 자료 검색 실패: {e}")
            continue
        n = 0
        for it in found:
            if it.link in used or n >= per:
                continue
            used.add(it.link)
            text = sources.fetch_article(it.link, limit=5000) if it.origin != "google" else ""
            out.append({"title": it.title, "link": it.link, "source": it.source, "published": it.published,
                        "text": text or getattr(it, "summary", ""), "extra": True})
            n += 1
        # 뉴스 말고 일반 웹(공식 홈페이지·이벤트 페이지 등)도 찾아봐요
        try:
            for it in sources.web_search(q, limit=4):
                if it.link in used or sum(1 for o in out if o.get("web")) >= 2 * (cands.index(c) + 1):
                    continue
                used.add(it.link)
                text = sources.fetch_article(it.link, limit=4000)
                if len(text) >= 200:
                    out.append({"title": it.title, "link": it.link, "source": "웹 검색", "published": time.time(),
                                "text": text, "extra": True, "web": True})
        except Exception as e:
            print(f"  ! 웹 검색 실패: {e}")
    print(f"  보충 자료 {len(out)}건 (웹 페이지 {sum(1 for o in out if o.get('web'))}건)")
    return out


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


def _brand(cfg: Config) -> dict:
    return {"main": cfg.get("magazine.logo_main", "tip"), "accent": cfg.get("magazine.logo_accent", "off"),
            "tagline": cfg.get("magazine.tagline", ""), "topics": cfg.get("magazine.topics", "")}


def _render_post(cfg: Config, out_dir: Path, post: dict, photos_meta: dict, version: int, issue: str) -> list[Path]:
    """원고 + 사진 정보로 카드 이미지를 만듭니다 (처음 만들 때와 사진 교체 때 공통)."""
    cd = json.loads(json.dumps(post["cards"]))
    default_credit = cfg.get("magazine.default_credit", "각 브랜드 공식 채널")
    photos = {}
    for slot, m in photos_meta.items():
        photos[slot] = out_dir / m["file"]
        credit = m.get("credit") or default_credit
        if slot == "cover":
            cd["cover"]["credit"] = credit
        elif slot.isdigit() and 0 < int(slot) <= len(cd["slides"]):
            cd["slides"][int(slot) - 1]["credit"] = credit
    if "cover" not in photos_meta and photos_meta:
        first = sorted((k for k in photos_meta if k.isdigit()), key=int)
        if first:
            cd["cover"]["credit"] = photos_meta[first[0]].get("credit") or default_credit
    return cards.render(cd, out_dir, photos, accent=cfg.get("cards.accent", "#FF5B1F"), brand=_brand(cfg),
                        handle=cfg.get("cards.handle", ""), issue=issue, version=version,
                        max_slides=int(cfg.get("cards.max_slides", 10)))


def _next_issue(state: dict, post: dict) -> str:
    series = (post["cards"].get("cover") or {}).get("series") or cards.SERIES_BY_CATEGORY.get(post.get("category"), "ISSUE")
    issues = state.setdefault("issues", {})
    issues[series] = issues.get(series, 0) + 1
    return f"{series} NO.{issues[series]:02d}"


def finalize(cfg: Config, state: dict, tg, post: dict, cand_ids: list[str], mode: str,
             photos: dict | None = None, demo: bool = False) -> str:
    """photos: { "cover" | "1" | "2" ...: (사진 bytes, 출처 문구) }"""
    now = time.time()
    pid = hashlib.sha1(f"{cand_ids}{now}".encode()).hexdigest()[:6]
    day = datetime.now(_tz(cfg)).strftime("%Y-%m-%d")
    out_dir = OUTPUT / ("demo" if demo else f"{day}-{pid}")
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    photos_meta = {}
    for slot, (data, credit) in (photos or {}).items():
        try:
            cards.save_photo(data, out_dir / "src" / f"{slot}.jpg")
            photos_meta[slot] = {"file": f"src/{slot}.jpg", "credit": credit}
        except Exception as e:  # 깨진 이미지 등은 건너뜀
            print(f"  ! 사진 저장 실패({slot}): {e}")
    (out_dir / "photos.json").write_text(json.dumps(photos_meta, ensure_ascii=False), encoding="utf-8")
    for m in photos_meta.values():
        if m["credit"] and m["credit"] not in post["credits"]:
            post["credits"].append(m["credit"])

    issue = "ISSUE NO.00" if demo else _next_issue(state, post)
    images = _render_post(cfg, out_dir, post, photos_meta, 1, issue)
    caption = writer.build_caption(cfg, post)
    post["final_caption"] = caption
    zpath = naver.build(post, images, out_dir, footer=cfg.get("blog.footer", ""))
    (out_dir / "post.json").write_text(json.dumps(post, ensure_ascii=False, indent=1), encoding="utf-8")

    state["posts"][pid] = {
        "id": pid, "mode": mode, "cand_ids": cand_ids, "created_at": now, "status": "draft",
        "title": post["blog"].get("title", ""), "dir": str(out_dir.relative_to(ROOT)),
        "images": [str(p.relative_to(ROOT)) for p in images], "caption": caption,
        "version": 1, "issue": issue, "manual": mode == "review",
    }
    for c in cand_ids:
        if c in state["candidates"]:
            state["candidates"][c]["status"] = "drafted"
    if tg is None:
        return pid
    state["last_draft"] = pid
    _send_preview(cfg, tg, state["posts"][pid], post, images, zpath, has_photos=bool(photos_meta))
    return pid


def _send_preview(cfg: Config, tg, p: dict, post: dict, images: list[Path], zpath: Path,
                  has_photos: bool, note: str = "") -> None:
    pid = p["id"]
    tg.send_photos(images, caption=f"{note}🖼 카드뉴스 미리보기 ({p['issue']})\n{post['blog'].get('title', '')}")
    tg.send_file(zpath, caption="📝 원고 꾸러미 — 카드 원본 이미지 + 네이버 블로그 원고(naver_post.html)가 들어 있어요")
    if p.get("manual"):
        tg.send("📷 <b>후기 카드가 준비됐어요!</b>\n압축 파일 속 card 이미지를 순서대로 인스타 앱에 올리고, "
                "아래 캡션을 길게 눌러 복사해서 붙여넣으세요. 음악도 앱에서 넣을 수 있어요 🎵")
        tg.send(html.escape(p["caption"]))
        tg.send("마음에 안 들면 다시 쓰거나 사진 번호를 바꿔 다시 보내주세요.",
                [[("🔄 다시 쓰기", f"r:{pid}"), ("🗑 폐기", f"x:{pid}")]])
        return
    checks = "\n".join(f"□ {html.escape(c)}" for c in post.get("check_items", [])[:8]) or "(없음)"
    tip = "" if has_photos else ("\n\n💡 <b>공식 이미지 넣기</b>: 사진을 보내면서 설명에 카드 번호와 출처를 적어주세요. "
                                 "예) <code>1 @brand_official</code> (1번 = 표지)")
    tg.send(f"<b>발행 전 확인할 항목</b>\n{checks}{tip}")
    tg.send(f"<b>인스타 캡션</b>\n{html.escape(p['caption'][:1500])}",
            [[("📤 인스타 발행", f"p:{pid}")], [("🔄 다시 쓰기", f"r:{pid}"), ("🗑 폐기", f"x:{pid}")]])


PHOTO_SLOT = re.compile(r"^\s*(표지|\d{1,2})\s*(?:번|장)?(?:\s+|$)(.*)$", re.S)


def replace_photos(cfg: Config, state: dict, tg, file_ids: list[str], caption: str) -> None:
    """가장 최근 원고의 지정한 카드에 사진을 넣고 다시 만듭니다."""
    m = PHOTO_SLOT.match(caption)
    pid = state.get("last_draft")
    p = state["posts"].get(pid) if pid else None
    if not p or p["status"] != "draft":
        tg.send("⚠️ 사진을 넣을 원고가 없어요. (발행·폐기된 원고에는 넣을 수 없어요)")
        return
    out_dir = ROOT / p["dir"]
    total = len(p["images"])
    start = 1 if m.group(1) == "표지" else int(m.group(1))
    credit = m.group(2).strip()
    meta = json.loads((out_dir / "photos.json").read_text(encoding="utf-8")) if (out_dir / "photos.json").exists() else {}
    placed = []
    for k, fid in enumerate(file_ids):
        no = start + k
        if no < 1 or no >= total:  # 마지막 장(마무리 카드)에는 사진이 들어가지 않아요
            continue
        slot = "cover" if no == 1 else str(no - 1)
        cards.save_photo(tg.download(fid), out_dir / "src" / f"{slot}.jpg")
        meta[slot] = {"file": f"src/{slot}.jpg", "credit": credit or (meta.get(slot) or {}).get("credit", "")}
        placed.append(no)
    if not placed:
        tg.send(f"⚠️ 카드 번호를 확인해 주세요. 이 원고는 1~{total - 1}번 카드에 사진을 넣을 수 있어요.")
        return
    (out_dir / "photos.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    post = json.loads((out_dir / "post.json").read_text(encoding="utf-8"))
    if credit and credit not in post.setdefault("credits", []):
        post["credits"].append(credit)
    p["version"] = p.get("version", 1) + 1
    images = _render_post(cfg, out_dir, post, meta, p["version"], p["issue"])
    p["caption"] = writer.build_caption(cfg, post)
    post["final_caption"] = p["caption"]
    zpath = naver.build(post, images, out_dir, footer=cfg.get("blog.footer", ""))
    (out_dir / "post.json").write_text(json.dumps(post, ensure_ascii=False, indent=1), encoding="utf-8")
    p["images"] = [str(x.relative_to(ROOT)) for x in images]
    nums = ", ".join(f"{n}번" for n in placed)
    _send_preview(cfg, tg, p, post, images, zpath, has_photos=True, note=f"📸 {nums} 카드에 사진을 넣었어요\n")


def review_post(cfg: Config, state: dict, tg, photos: list[bytes], text: str) -> str | None:
    """직접 다녀온 곳: 사진 여러 장 + 줄글 → 현장형 카드 + 캡션 (업로드는 직접)."""
    from io import BytesIO
    from PIL import Image, ImageOps
    photos = photos[: max(1, int(cfg.get("cards.max_slides", 10)) - 2)]
    tg.send(f"📷 사진 {len(photos)}장과 후기로 카드를 만드는 중…")
    small = []
    for data in photos:  # AI가 사진을 볼 수 있게 작게 줄여서 전달
        im = ImageOps.exif_transpose(Image.open(BytesIO(data))).convert("RGB")
        im.thumbnail((1024, 1024))
        buf = BytesIO(); im.save(buf, "JPEG", quality=85); small.append(buf.getvalue())
    cid = _add_candidate(state, text[:40] or "직접 다녀온 후기", source="직접 방문", text=text, origin="review")
    post = writer.generate(cfg, [state["candidates"][cid]], mode="review", images=small)
    post["cards"]["template"] = "A"
    post["cards"].setdefault("cover", {})["series"] = "REVIEW"
    post["cards"]["slides"] = post["cards"]["slides"][: len(photos)]
    post["sources"] = []
    if "직접 촬영" not in post.setdefault("credits", []):
        post["credits"].insert(0, "직접 촬영")
    return finalize(cfg, state, tg, post, [cid], "review",
                    photos={str(i): (data, "직접 촬영") for i, data in enumerate(photos, 1)})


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
            if p["mode"] == "review":
                src = ROOT / p["dir"] / "src"
                photos = [f.read_bytes() for f in sorted(src.glob("[0-9]*.jpg"), key=lambda f: int(f.stem))]
                cand = state["candidates"].get(p["cand_ids"][0], {}) if p["cand_ids"] else {}
                review_post(cfg, state, tg, photos, cand.get("text", "") + "\n(이전과 다른 제목·표현으로 써주세요)")
            else:
                produce(cfg, state, tg, p["cand_ids"], p["mode"], extra="이전 원고와 다른 제목·구성·표현으로 새로 써주세요.")
    elif action == "x":
        p = state["posts"].get(ident)
        if p:
            p["status"] = "discarded"
            shutil.rmtree(ROOT / p["dir"], ignore_errors=True)
        tg.clear_buttons(msg_id, "🗑 폐기했어요")


GREETINGS = {"안녕", "안녕하세요", "하이", "헬로", "ㅎㅇ", "hi", "hello", "hey", "테스트", "test", "시작",
             "반가워", "고마워", "감사", "감사합니다", "ㅇㅇ", "ㄱㄱ", "응", "네", "넹", "ok", "오케이"}

SNS_HOSTS = ("instagram.com", "tiktok.com", "threads.net", "threads.com", "x.com", "twitter.com",
             "facebook.com", "youtube.com/shorts")


def _file_ids(msg: dict) -> list[str]:
    if msg.get("photo_ids"):
        return list(msg["photo_ids"])
    if msg.get("photo"):
        return [max(msg["photo"], key=lambda p: p.get("file_size", 0) or p.get("width", 0))["file_id"]]
    doc = msg.get("document") or {}
    if doc.get("mime_type", "") in ("image/jpeg", "image/png", "image/webp", "image/heic"):
        return [doc["file_id"]]
    return []


def handle_message(cfg: Config, state: dict, tg, msg: dict) -> None:
    note = (msg.get("caption") or "").strip()
    file_ids = _file_ids(msg)
    if file_ids:
        if note.startswith("후기"):
            text = note[2:].lstrip(" :：\n")
            if len(text) < 5:
                # 글은 다음 메시지로 받기
                state["pending_review"] = {"file_ids": file_ids, "at": time.time()}
                tg.send(f"📷 사진 {len(file_ids)}장 받았어요! 이제 후기 내용을 글로 보내주세요. (30분 안에)")
                return
            review_post(cfg, state, tg, [tg.download(f) for f in file_ids], text)
        elif PHOTO_SLOT.match(note):
            replace_photos(cfg, state, tg, file_ids, note)
        elif len(file_ids) > 1:
            tg.send("사진을 여러 장 보내셨네요! 설명 첫 단어를 정해 주세요.\n"
                    "• <b>후기</b> 내용… → 직접 다녀온 후기 카드\n• <b>2</b> @출처 → 최근 원고 2번 카드부터 사진 넣기")
        else:
            doc = msg.get("document") or {}
            screenshot_post(cfg, state, tg, file_ids[0], doc.get("mime_type") or "image/jpeg", note)
        return

    text = (msg.get("text") or "").strip()
    pend = state.get("pending_review")
    if pend and text and not text.startswith("/") and time.time() - pend.get("at", 0) < 1800:
        state.pop("pending_review", None)
        review_post(cfg, state, tg, [tg.download(f) for f in pend["file_ids"]], text)
        return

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
        if re.sub(r"[\s!?.~ㅎㅋㅠㅜ^]+", "", keyword).lower() in GREETINGS:
            tg.send("안녕하세요! 👋 저는 tipoff 카드뉴스 봇이에요.\n" + HELP)
            return
        if len(keyword) < 2 or len(keyword) > 60:
            tg.send("키워드는 2~60자로 보내주세요. 예) 두바이 쫀득쿠키")
            return
        topic_post(cfg, state, tg, keyword, "\n".join(lines[1:]).strip())


def _merge_albums(ups: list[dict]) -> list[dict]:
    """텔레그램은 사진 여러 장을 한 장씩 따로 보내요. 같은 묶음(media_group_id)을 한 메시지로 합칩니다."""
    out, groups = [], {}
    for u in ups:
        m = u.get("message")
        gid = m.get("media_group_id") if m else None
        if not gid:
            out.append(u)
            continue
        fids = _file_ids(m)
        if gid in groups:
            g = groups[gid]
            g["message"]["photo_ids"].extend(fids)
            if m.get("caption") and not g["message"].get("caption"):
                g["message"]["caption"] = m["caption"]
            g["update_id"] = max(g["update_id"], u["update_id"])
            continue
        m2 = {k: v for k, v in m.items() if k not in ("photo", "document")}
        m2["photo_ids"] = fids
        g = {"update_id": u["update_id"], "message": m2}
        groups[gid] = g
        out.append(g)
    return out


def cmd_poll(cfg: Config, state: dict) -> None:
    from .telegram import Telegram
    tg = Telegram(cfg)
    ups = _merge_albums(tg.updates(int(state.get("tg_offset", 0))))
    print(f"텔레그램 업데이트 {len(ups)}건")
    for u in ups:
        state["tg_offset"] = max(int(state.get("tg_offset", 0)), u["update_id"] + 1)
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
