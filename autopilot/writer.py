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
    "cover": {"eyebrow": "6자 이내 라벨 (예: 12월 신메뉴)", "title": "표지 제목. 3줄 이내, 줄바꿈은 \\n, 한 줄 9자 이내", "subtitle": "한 줄 요약 25자 이내"},
    "slides": [{"tag": "4자 이내 분류", "brand": "브랜드명", "title": "메뉴/제품/팝업 이름. 2줄 이내",
                "rows": [{"label": "4자 이내", "value": "20자 이내"}], "note": "한 줄 팁 30자 이내. 강조는 **굵게**"}],
    "outro": {"eyebrow": "마무리 라벨", "title": "2줄 이내 마무리 문구. 강조할 단어는 [대괄호]", "subtitle": "25자 이내"}
  },
  "instagram_caption": "인스타 캡션 (첫 줄이 가장 중요, 이모지 약간, 마지막에 해시태그 10~15개)",
  "check_items": ["발행 전 사람이 원문과 대조해야 할 사실 (가격·날짜·장소 등). 원문에 없던 정보는 '원문에 없음'이라고 표시"],
  "sources": [{"title": "출처 이름", "url": "주소"}]
}"""

RULES = """작성 규칙 (반드시 지킬 것):
1. 사실 정보(메뉴명, 가격, 기간, 장소, 할인율)는 아래 [자료]에 있는 내용만 씁니다. 자료에 없으면 지어내지 말고 "공식 채널 확인 필요"라고 씁니다.
2. 기사 문장을 그대로 베끼지 말고 완전히 새 문장으로 씁니다. 다른 사람의 후기·사진 묘사를 지어내지 않습니다.
3. 직접 먹어보거나 가본 것처럼 쓰지 않습니다 (예: "먹어보니 맛있었어요" 금지). 정보 정리 톤으로 씁니다.
4. 과장·낚시 표현(역대급, 미쳤다, 무조건 등)은 쓰지 않습니다.
5. 블로그 본문은 공백 포함 {min_chars}자 이상, 소제목 3~5개. 네이버 검색에 잘 걸리도록 메인 키워드를 제목·도입·소제목 1곳에 자연스럽게 넣습니다.
6. 카드뉴스 slides는 3~6장. 카드 한 장에 정보 하나. 글자 수 제한을 꼭 지킵니다 (이미지에 들어갑니다).
7. 오늘 날짜는 {today}입니다. 이미 끝난 행사는 "종료"로 표시합니다.
8. 출력은 JSON 하나만. 설명이나 코드블록 없이."""


def _system(cfg: Config) -> str:
    today = datetime.now(ZoneInfo(cfg.get("timezone", "Asia/Seoul"))).strftime("%Y년 %m월 %d일")
    persona = cfg.get("blog.persona", "")
    return (f"당신은 네이버 블로그와 인스타그램 카드뉴스를 만드는 에디터입니다.\n캐릭터: {persona}\n\n"
            + RULES.format(min_chars=cfg.get("blog.min_chars", 1500), today=today)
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


def _parse(text: str) -> dict:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise ValueError("JSON을 찾지 못했어요")
    return json.loads(text[start:end + 1])


def _validate(post: dict) -> dict:
    for k in ("blog", "cards", "instagram_caption"):
        if k not in post:
            raise ValueError(f"원고에 '{k}'가 빠졌어요")
    if not post["cards"].get("slides"):
        raise ValueError("카드 슬라이드가 비어 있어요")
    post.setdefault("check_items", [])
    post.setdefault("sources", [])
    post.setdefault("category", "food")
    return post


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


def generate(cfg: Config, materials: list[dict], mode: str = "single", extra: str = "") -> dict:
    """materials: [{title, link, source, published, text}] — 사용자가 고른 소식과 원문."""
    blocks = []
    for i, m in enumerate(materials, 1):
        date = datetime.fromtimestamp(m.get("published") or time.time()).strftime("%Y-%m-%d")
        blocks.append(f"[자료 {i}]\n제목: {m['title']}\n출처: {m.get('source', '')} ({date})\n"
                      f"주소: {m.get('link', '')}\n본문:\n{m.get('text') or m.get('summary') or '(본문을 가져오지 못함 — 제목 정보만 사용)'}")
    if mode == "roundup":
        task = ("아래 자료들을 묶어 '모음 정리' 포스트를 만들어 주세요. 자료 하나당 카드 1장, "
                "블로그는 자료별 소제목으로 정리합니다. 성격이 다른 자료가 섞이면 공통 주제로 제목을 정합니다.")
    elif mode == "topic":
        task = ("사용자가 SNS에서 보고 관심이 생긴 주제로 포스트를 만들어 주세요. 주제는 '추가 요청'에 있습니다. "
                "아래 자료 중 주제와 관련 없는 자료는 무시하고, 여러 자료에서 확인되는 사실을 중심으로 정리합니다. "
                "매장·브랜드마다 다른 정보(가격, 기간, 장소)는 섞지 말고 구분해서 씁니다. "
                "유행 이유나 반응을 쓸 때도 자료에 있는 내용만 씁니다.")
    else:
        task = "아래 자료로 단독 포스트를 만들어 주세요. 정보가 적으면 카드 슬라이드를 3장으로 짧게 구성합니다."
    if extra:
        task += f"\n추가 요청: {extra}"
    user = task + "\n\n" + "\n\n".join(blocks)

    system = _system(cfg)
    last_err = None
    for _ in range(2):
        try:
            return _validate(_parse(_call(cfg, system, user)))
        except (ValueError, json.JSONDecodeError) as e:
            last_err = e
            user += "\n\n(이전 응답이 올바른 JSON이 아니었어요. 형식에 맞는 JSON만 다시 출력해 주세요.)"
    raise RuntimeError(f"원고 형식 오류: {last_err}")
