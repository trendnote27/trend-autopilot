"""카드뉴스 이미지(1080×1350 JPEG)를 만듭니다. HTML 템플릿 → 크롬으로 캡처."""
from __future__ import annotations

import html
import os
import re
from pathlib import Path

from jinja2 import Environment, FileSystemLoader
from markupsafe import Markup

TEMPLATES = Path(__file__).parent / "templates"

THEMES = {
    "food":   {"main": "#FF5A36", "bg": "#FFF6EC", "ink": "#1E1A17", "soft": "#FBE3D3", "accent": "#FFC93C", "on_main": "#FFFFFF"},
    "beauty": {"main": "#E8577E", "bg": "#FFF3F6", "ink": "#22161B", "soft": "#FADDE6", "accent": "#FFB8CB", "on_main": "#FFFFFF"},
    "popup":  {"main": "#5B3DF5", "bg": "#F4F1FF", "ink": "#16132B", "soft": "#E2DCFF", "accent": "#C6F432", "on_main": "#FFFFFF"},
    "sale":   {"main": "#E5242B", "bg": "#FFF8E8", "ink": "#1F1414", "soft": "#FDE6C4", "accent": "#FFD43B", "on_main": "#FFFFFF"},
}


def _env() -> Environment:
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=True)
    env.filters["nl2br"] = lambda s: Markup("<br>".join(html.escape(str(s or "")).split("\n")))
    # **강조** → <b>강조</b>
    env.filters["safe_bold"] = lambda s: Markup(re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html.escape(str(s or ""))))
    # 마무리 카드 제목의 [강조] → 포인트 색
    env.filters["accent"] = lambda s: Markup(re.sub(r"\[(.+?)\]", r"<em>\1</em>", str(s)))
    return env


def build_pages(cards: dict, category: str, handle: str, source_note: str) -> list[str]:
    """원고의 cards 데이터 → 슬라이드별 HTML 목록."""
    env = _env()
    tpl = env.get_template("card.html")
    theme = THEMES.get(category, THEMES["food"])
    slides = [("cover", cards.get("cover") or {})]
    slides += [("item", s) for s in cards.get("slides") or []]
    slides.append(("outro", cards.get("outro") or {"title": "저장해두고\n[꼭] 가보세요", "subtitle": ""}))
    total = len(slides)
    pages = []
    for i, (kind, s) in enumerate(slides, 1):
        pages.append(tpl.render(kind=kind, s=s, t=theme, idx=f"{i:02d}", total=f"{total:02d}",
                                W=1080, H=1350, handle=handle, source_note=source_note,
                                footer_label=(cards.get("cover") or {}).get("eyebrow", "")))
    return pages


def render(cards: dict, category: str, out_dir: Path, handle: str = "",
           source_note: str = "", width: int = 1080, height: int = 1350, max_slides: int = 10) -> list[Path]:
    from playwright.sync_api import sync_playwright

    cards = dict(cards)
    cards["slides"] = (cards.get("slides") or [])[: max(1, max_slides - 2)]
    pages = build_pages(cards, category, handle, source_note)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    with sync_playwright() as p:
        chrome = os.getenv("CHROME_PATH")  # 로컬 테스트용(설치된 크롬 사용). Actions에선 비워둠
        browser = p.chromium.launch(executable_path=chrome) if chrome else p.chromium.launch()
        page = browser.new_page(viewport={"width": width, "height": height}, device_scale_factor=1)
        for i, doc in enumerate(pages, 1):
            page.set_content(doc, wait_until="load")
            page.evaluate("document.fonts.ready")
            page.wait_for_timeout(150)
            path = out_dir / f"card_{i:02d}.jpg"
            # 인스타그램 API는 JPEG만 받습니다
            page.screenshot(path=str(path), type="jpeg", quality=92,
                            clip={"x": 0, "y": 0, "width": width, "height": height})
            paths.append(path)
        browser.close()
    return paths
