"""매일 아침: 소식 수집 → 브랜드 매칭 → 점수 → 상위 후보 선정."""
from __future__ import annotations

import hashlib
import time
from difflib import SequenceMatcher

from . import sources
from .brands import BrandIndex
from .config import Config

CATEGORY_LABEL = {"food": "음식", "beauty": "뷰티", "popup": "팝업", "sale": "할인"}
CATEGORY_EMOJI = {"food": "🍔", "beauty": "💄", "popup": "🎪", "sale": "🏷️"}
SALE_WORDS = ["할인", "1+1", "세일", "반값", "쿠폰", "증정", "특가", "%"]
POPUP_WORDS = ["팝업"]


def _batched(seq, n):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def gather(cfg: Config, index: BrandIndex, state: dict) -> list[sources.Item]:
    items: list[sources.Item] = []
    days = int(cfg.get("max_age_days", 3))
    use_bing = cfg.get("sources.bing_news", True)
    use_google = cfg.get("sources.google_news", True)

    def search(q: str, cat: str):
        found = []
        if use_bing:
            found += sources.bing_news(q)
        if use_google:
            found += sources.google_news(q, days)
        for it in found:
            it.query_category = cat
        items.extend(found)
        print(f"  · [{cat}] {q} → {len(found)}건")

    # 1) 카테고리 키워드 검색
    for cat, queries in (cfg.get("queries") or {}).items():
        for q in queries:
            search(q, cat)

    # 2) 집중 감시 브랜드: 6개씩 묶어 OR 검색
    topic = {"food": "(신메뉴 OR 출시 OR 할인 OR 이벤트)",
             "beauty": "(신제품 OR 출시 OR 할인 OR 팝업)"}
    for cat in ("food", "beauty"):
        for group in _batched(index.tier1(cat), 6):
            names = " OR ".join(f'"{b.name}"' for b in group)
            search(f"({names}) {topic[cat]}", cat)

    # 3) 공식 페이지 변경 감지
    if cfg.get("sources.page_watch", True):
        for b in index.brands:
            if b.tier == 1 and b.watch_url:
                prev = state["page_hashes"].get(b.watch_url)
                new, current = sources.watch_page(b.watch_url, prev)
                state["page_hashes"][b.watch_url] = current
                for it in new:
                    it.title = f"[{b.name} 공식] {it.title}"
                    it.query_category = b.category
                items.extend(new)
                print(f"  · 공식 페이지 {b.name}: 새 항목 {len(new)}개" + (" (기준점 저장)" if prev is None else ""))
    return items


def classify(it: sources.Item) -> str:
    text = it.title + " " + it.summary
    if any(w in it.title for w in POPUP_WORDS):
        return "popup"
    if any(w in text for w in SALE_WORDS) and "신메뉴" not in it.title:
        return "sale"
    if it.brands:
        return it.brands[0].category
    return it.query_category or "food"


def score(cfg: Config, it: sources.Item) -> float:
    w = cfg.get("scoring") or {}
    s = 0.0
    if it.brands:
        s += w.get("tier1_brand", 5) if any(b.tier == 1 for b in it.brands) else w.get("tier2_brand", 3)
    s += sum(w.get("keyword_hit", 1) for kw in w.get("hot_words", []) if kw in it.title)
    if time.time() - it.published < 86400:
        s += w.get("fresh_bonus", 2)
    if it.origin == "watch":
        s += 3  # 공식 출처는 정확도가 높으니 우선
    return s


def select(cfg: Config, index: BrandIndex, state: dict, items: list[sources.Item]) -> list[dict]:
    max_age = int(cfg.get("max_age_days", 3)) * 86400
    excludes = cfg.get("exclude_keywords") or []
    now = time.time()
    pool: list[tuple[float, sources.Item]] = []
    keys = set()
    for it in items:
        if not it.title or it.key in keys or it.key in state["seen"]:
            continue
        keys.add(it.key)
        if now - it.published > max_age:
            continue
        if any(x in it.title for x in excludes):
            continue
        it.brands = index.match(it.title + " " + it.summary[:120])
        cat = classify(it)
        # 브랜드가 안 잡힌 음식·뷰티 기사는 정보성이 약한 경우가 많아 핵심어 2개 이상일 때만 남김
        if not it.brands and cat in ("food", "beauty"):
            hot = sum(1 for kw in cfg.get("scoring.hot_words", []) if kw in it.title)
            if hot < 2:
                continue
        pool.append((score(cfg, it), it))

    # 점수가 같으면 원문 주소를 바로 알 수 있는 빙/공식 페이지 결과를 구글보다 먼저
    pool.sort(key=lambda x: (-x[0], x[1].origin == "google", -x[1].published))
    chosen: list[sources.Item] = []
    for _, it in pool:
        # 같은 소식을 여러 언론사가 쓴 경우 하나만
        if any(_same_story(it, c) for c in chosen):
            state["seen"][it.key] = now
            continue
        chosen.append(it)
        if len(chosen) >= int(cfg.get("daily_candidates", 8)):
            break

    out = []
    for it in chosen:
        cid = hashlib.sha1((it.key + str(now)).encode()).hexdigest()[:6]
        cand = {
            "id": cid,
            "title": it.title,
            "link": it.link,
            "source": it.source,
            "published": it.published,
            "summary": it.summary,
            "origin": it.origin,
            "category": classify(it),
            "brands": [b.name for b in it.brands],
            "found_at": now,
            "status": "proposed",
        }
        state["candidates"][cid] = cand
        state["seen"][it.key] = now
        out.append(cand)
    return out


def _same_story(a: sources.Item, b: sources.Item) -> bool:
    shared = {x.name for x in a.brands} & {x.name for x in b.brands}
    ratio = SequenceMatcher(None, a.title, b.title).ratio()
    return ratio > 0.75 or (bool(shared) and ratio > 0.45)


def research(cfg: Config, keyword: str, days: int = 14, limit: int = 4) -> list[sources.Item]:
    """사용자가 던진 키워드로 관련 기사를 찾습니다 (SNS에서 본 주제 → 원고)."""
    found = sources.bing_news(keyword) + sources.google_news(keyword, days)
    now = time.time()
    found = [it for it in found if it.title and now - it.published <= days * 86400]
    # 원문 주소를 바로 알 수 있는 빙 결과 우선, 그다음 최신순
    found.sort(key=lambda it: (it.origin == "google", -it.published))
    out: list[sources.Item] = []
    for it in found:
        if any(SequenceMatcher(None, it.title, o.title).ratio() > 0.6 for o in out):
            continue
        out.append(it)
        if len(out) >= limit:
            break
    return out


def run(cfg: Config, state: dict) -> list[dict]:
    index = BrandIndex.from_config(cfg.brands, cfg.ftc)
    print(f"브랜드 목록: 집중 감시 {sum(1 for b in index.brands if b.tier == 1)}개 / "
          f"공정위 목록 {sum(1 for b in index.brands if b.tier == 2)}개")
    items = gather(cfg, index, state)
    print(f"수집 {len(items)}건")
    picked = select(cfg, index, state, items)
    print(f"후보 {len(picked)}건 선정")
    return picked
