"""Claude API로 블로그 원고 + 카드뉴스 문구 + 인스타 캡션을 한 번에 만듭니다."""
from __future__ import annotations

import json
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import requests

from .config import Config

API_URL = "https://api.anthropic.com/v1/messages"

SCHEMA = """{
  "category": "food | beauty | popup | sale 중 하나",
  "keyword": "네이버 검색용 메인 키워드 (예: 맘스터치 신메뉴)",
  "blog": {
    "title": "블로그 제목 25~40자. 메인 키워드를 앞쪽에",
    "intro": "도입 2~3문장 (줄바꿈은 \\n)",
    "summary": [{"label": "기간", "value": "..."}, {"label": "가격", "value": "..."}, {"label": "장소", "value": "..."}],
    "sections": [{"heading": "소제목", "body": "본문. 문단 사이 \\n\\n"}],
    "tips": ["방문·구매 팁 2~4개"],
    "outro": "마무리 1~2문장",
    "tags": ["네이버 태그 8~12개, # 없이"]
  },
  "cards": {
    "template": "A 또는 B. A=장소·현장 소개(팝업, 전시, 매장, 직접 가본 곳) / B=정보 정리(신메뉴, 신제품, 할인, 공연·콘서트 일정 모음)",
    "cover": {"series": "POP-UP, NEW MENU, BEAUTY, SALE, CONCERT, EXHIBITION, ISSUE, REVIEW 중 하나",
              "number": "여러 개를 모은 글이면 개수 숫자(예: 5), 아니면 빈칸",
              "kicker": "제목 위 작은 줄 22자 이내. 상황·맥락으로 말 걸기 (예: 이번 주말엔 여기 어때요?)",
              "headline": "두 줄 제목. 줄바꿈 \\n, 한 줄 10자 이내. 가장 중요한 단어 하나만 [대괄호]로 강조"},
    "slides": [
      "A형 장: {\"title\": \"장소·제품 이름 16자 이내, 강조 단어 하나 [대괄호]\", \"desc\": \"설명 2문장 75자 이내\", \"meta\": [\"칩 최대 3개, 각 12자 이내 (장소, 기간, 가격, 입장료 등)\"]}",
      "B형 장: {\"label\": \"브랜드 X 메뉴명 18자 이내\", \"body\": \"2~3문장 90자 이내, 핵심 구절 하나 **굵게**\", \"facts\": [\"칩 최대 3개, 각 12자 이내\"]}"
    ]
  },
  "caption": {
    "hook": "캡션 첫 줄. 스크롤을 멈추게 하는 한 문장 + 이모지 1개",
    "intro": "소개 2~3문장",
    "info": ["📍 장소: ...", "🗓 기간: ...", "⏰ 시간: ...", "💰 가격: ... (자료에 있는 항목만, 없으면 넣지 않기)"],
    "question": "댓글을 부르는 질문 한 문장 (예: 여러분은 어떤 메뉴가 제일 땡기세요?)",
    "hashtags": ["10~15개, # 없이"]
  },
  "credits": ["카드에 표시할 사진·정보 출처 (예: 각 브랜드 공식 채널, 네이버 플레이스)"],
  "check_items": ["발행 전 사람이 원문과 대조해야 할 사실 (가격·날짜·장소 등). 원문에 없던 정보는 '원문에 없음'이라고 표시"],
  "sources": [{"title": "출처 이름", "url": "주소"}]
}"""

RULES = """작성 규칙 (반드시 지킬 것):
1. 사실 정보(메뉴명, 가격, 기간, 장소, 할인율)는 아래 [자료]에 있는 내용만 씁니다. 자료에 없으면 지어내지 말고 "공식 채널 확인 필요"라고 씁니다.
2. 기사 문장을 그대로 베끼지 말고 완전히 새 문장으로 씁니다. 다른 사람의 후기를 지어내지 않습니다.
3. {experience_rule}
4. 말투는 트렌드 매거진 에디터처럼 친근하고 위트 있게. 표지 kicker로 말을 걸고 headline으로 핵심을 찌릅니다.
   (좋은 예: kicker "네...? 이게 천 원대라고요?" / headline "요거트찹쌀떡\n[신상] 총정리")
   단, 사실을 부풀리는 표현(역대급, 무조건, 전국 최초 등 근거 없는 말)은 쓰지 않습니다.
5. 블로그 본문은 공백 포함 {min_chars}자 이상, 소제목 3~5개. 메인 키워드를 제목·도입·소제목 1곳에 자연스럽게 넣습니다.
6. 카드 slides는 3~6장, 한 장에 정보 하나. 글자 수 제한을 꼭 지킵니다 (이미지에 들어갑니다).
7. 오늘 날짜는 {today}입니다. 이미 끝난 행사는 "종료"로 표시합니다.
8. 출력은 JSON 하나만. 설명이나 코드블록 없이.
9. 주제는 팝업·신메뉴·뷰티·할인이 중심이지만, 사용자가 직접 요청한 주제(콘서트, 전시, 여행 등 문화·라이프스타일)도 씁니다.
   다만 자료가 요청한 주제와 관련이 없거나 사실 정보가 너무 적어 쓸 수 없으면,
   원고 대신 {{"error": "쓸 수 없는 이유를 한 문장으로"}} 만 출력합니다."""

NO_EXPERIENCE = "직접 먹어보거나 가본 것처럼 쓰지 않습니다 (예: \"먹어보니 맛있었어요\" 금지). 소식을 전하는 톤으로 씁니다."
REVIEW_EXPERIENCE = ("이 글은 사용자가 직접 다녀온 후기입니다. 사용자 글에 있는 경험·느낌은 1인칭 후기 말투로 살리되, "
                     "사용자가 말하지 않은 경험(맛, 분위기, 대기 시간 등)은 지어내지 않습니다.")


def _system(cfg: Config, review: bool = False) -> str:
    today = datetime.now(ZoneInfo(cfg.get("timezone", "Asia/Seoul"))).strftime("%Y년 %m월 %d일")
    persona = cfg.get("blog.persona", "")
    return (f"당신은 트렌드 매거진 계정의 네이버 블로그와 인스타그램 카드뉴스를 만드는 에디터입니다.\n캐릭터: {persona}\n\n"
            + RULES.format(min_chars=cfg.get("blog.min_chars", 1500), today=today,
                           experience_rule=REVIEW_EXPERIENCE if review else NO_EXPERIENCE)
            + "\n\n출력 JSON 형식:\n" + SCHEMA)


def _call(cfg: Config, system: str, user: str | list) -> str:
    key = cfg.secrets.anthropic_key
    if not key:
        raise RuntimeError("ANTHROPIC_API_KEY가 설정되지 않았어요.")
    body = {
        "model": cfg.get("llm.model", "claude-sonnet-5-5"),
        "max_tokens": int(cfg.get("llm.max_tokens", 4000)),
        "system": system,
        "messages": [{"role": "user", "content": user}],
    }
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    for attempt in range(3):
        r = requests.post(API_URL, headers=headers, json=body, timeout=180)
        if r.status_code in (429, 500, 502, 503, 529):
            time.sleep(10 * (attempt + 1))
            continue
        if r.status_code != 200:
            raise RuntimeError(f"Claude API 오류 {r.status_code}: {r.text[:300]}")
        data = r.json()
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    raise RuntimeError("Claude API가 계속 바빠요. 잠시 후 다시 시도해 주세요.")


class CannotWrite(RuntimeError):
    """AI가 '이 자료로는 쓸 수 없다'고 판단한 경우."""


def _parse(text: str) -> dict:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise ValueError(f"원고 대신 이런 답이 왔어요: {text[:150]}")
    data = json.loads(text[start:end + 1])
    if isinstance(data, dict) and data.get("error") and "blog" not in data:
        raise CannotWrite(data["error"])
    return data


def _validate(post: dict) -> dict:
    for k in ("blog", "cards"):
        if k not in post:
            raise ValueError(f"원고에 '{k}'가 빠졌어요")
    if not post["cards"].get("slides"):
        raise ValueError("카드 슬라이드가 비어 있어요")
    if "caption" not in post and "instagram_caption" not in post:
        raise ValueError("인스타 캡션이 빠졌어요")
    post["cards"].setdefault("template", "B")
    post["cards"].setdefault("cover", {})
    post.setdefault("check_items", [])
    post.setdefault("sources", [])
    post.setdefault("credits", [])
    post.setdefault("category", "food")
    return post


def build_caption(cfg: Config, post: dict) -> str:
    """매거진 캡션 조립: 후킹 → 소개 → 정보 → 질문 → 시그니처 → ©redit → 해시태그."""
    if post.get("instagram_caption") and not post.get("caption"):
        return post["instagram_caption"]
    c = post.get("caption") or {}
    parts = [c.get("hook", "").strip(), c.get("intro", "").strip()]
    info = [x.strip() for x in c.get("info") or [] if x and "확인 필요" not in x]
    if info:
        parts.append("\n".join(info))
    parts.append(c.get("question", "").strip())
    sig = (cfg.get("magazine.signature") or "").strip()
    if sig:
        parts.append(sig)
    credits = [x for x in post.get("credits") or [] if x] or [cfg.get("magazine.default_credit", "각 브랜드 공식 채널")]
    parts.append("©redit | " + ", ".join(dict.fromkeys(credits)))
    max_tags = int(cfg.get("instagram.hashtags_max", 15))
    tags = [t.lstrip("#").replace(" ", "") for t in c.get("hashtags") or [] if t]
    if tags:
        parts.append(" ".join("#" + t for t in list(dict.fromkeys(tags))[:max_tags]))
    return "\n\n".join(p for p in parts if p)


def read_screenshot(cfg: Config, image: bytes, media_type: str = "image/jpeg", note: str = "") -> dict:
    """SNS 캡처 이미지에서 주제 키워드와 사실 정보를 읽어냅니다."""
    import base64
    system = ("당신은 SNS 캡처 이미지를 읽고 블로그 소재를 정리하는 도우미입니다. "
              "이미지에 실제로 보이는 정보만 적고, 보이지 않는 건 추측하지 않습니다. 출력은 JSON 하나만.")
    prompt = ("이 캡처에서 블로그·카드뉴스로 다룰 주제를 찾아 주세요.\n"
              + (f"사용자 메모: {note}\n" if note else "")
              + '형식: {"keyword": "뉴스 검색용 키워드 2~5단어 (브랜드명·제품/메뉴명 포함)", '
                '"facts": ["이미지에서 읽은 사실: 브랜드, 제품/메뉴명, 가격, 기간, 장소 등"], '
                '"topic": "한 줄 주제 설명"}')
    content = [{"type": "image", "source": {"type": "base64", "media_type": media_type,
                                             "data": base64.b64encode(image).decode()}},
               {"type": "text", "text": prompt}]
    data = _parse(_call(cfg, system, content))
    data.setdefault("keyword", "")
    data.setdefault("facts", [])
    return data


def generate(cfg: Config, materials: list[dict], mode: str = "single", extra: str = "",
             images: list[bytes] | None = None) -> dict:
    """materials: [{title, link, source, published, text}] — 사용자가 고른 소식과 원문.
    images: 후기형일 때 사용자가 보낸 사진 (순서대로 카드 1장씩)."""
    blocks = []
    for i, m in enumerate(materials, 1):
        date = datetime.fromtimestamp(m.get("published") or time.time()).strftime("%Y-%m-%d")
        blocks.append(f"[자료 {i}]\n제목: {m['title']}\n출처: {m.get('source', '')} ({date})\n"
                      f"주소: {m.get('link', '')}\n본문:\n{m.get('text') or m.get('summary') or '(본문을 가져오지 못함 — 제목 정보만 사용)'}")
    if mode == "roundup":
        task = ("아래 자료들을 묶어 '모음 정리' 포스트를 만들어 주세요. 자료 하나당 카드 1장, "
                "블로그는 자료별 소제목으로 정리합니다. 성격이 다른 자료가 섞이면 공통 주제로 제목을 정합니다. "
                "cover.number에는 소개하는 개수를 넣습니다.")
    elif mode == "topic":
        task = ("사용자가 SNS에서 보고 관심이 생긴 주제로 포스트를 만들어 주세요. 주제는 '추가 요청'에 있습니다. "
                "아래 자료 중 주제와 관련 없는 자료는 무시하고, 여러 자료에서 확인되는 사실을 중심으로 정리합니다. "
                "매장·브랜드마다 다른 정보(가격, 기간, 장소)는 섞지 말고 구분해서 씁니다. "
                "유행 이유나 반응을 쓸 때도 자료에 있는 내용만 씁니다.")
    elif mode == "review":
        n = len(images or [])
        task = (f"사용자가 직접 다녀온 곳의 후기 포스트를 만들어 주세요. 첨부한 사진 {n}장은 카드에 순서대로 한 장씩 들어갑니다. "
                f"cards.template은 반드시 \"A\", cover.series는 \"REVIEW\", slides는 정확히 {n}개를 사진 순서대로 만듭니다. "
                "각 장의 title·desc는 그 사진에 보이는 것과 사용자 글 내용을 연결해서 씁니다. "
                "사진에서 읽을 수 없는 가게 이름·가격은 사용자 글에 있을 때만 씁니다. credits에는 \"직접 촬영\"을 넣습니다.")
    else:
        task = "아래 자료로 단독 포스트를 만들어 주세요. 정보가 적으면 카드 슬라이드를 3장으로 짧게 구성합니다."
    if extra:
        task += f"\n추가 요청: {extra}"
    text = task + "\n\n" + "\n\n".join(blocks)

    content: str | list = text
    if images:
        import base64
        content = []
        for i, img in enumerate(images, 1):
            content.append({"type": "text", "text": f"[사진 {i}]"})
            content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                         "data": base64.b64encode(img).decode()}})
        content.append({"type": "text", "text": text})

    system = _system(cfg, review=(mode == "review"))
    last_err = None
    for _ in range(2):
        try:
            return _validate(_parse(_call(cfg, system, content)))
        except (ValueError, json.JSONDecodeError) as e:
            last_err = e
            retry = "\n\n(이전 응답이 올바른 JSON이 아니었어요. 형식에 맞는 JSON만 다시 출력해 주세요.)"
            if isinstance(content, list):
                content[-1]["text"] += retry
            else:
                content += retry
    raise RuntimeError(f"원고 형식 오류: {last_err}")
