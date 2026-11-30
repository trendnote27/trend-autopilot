"""매거진 스타일 카드뉴스(1080×1350 JPEG)를 만듭니다. HTML 템플릿 → 크롬으로 캡처.

템플릿
  A (현장형): 표지 → 장소·현장 사진 장 → 마무리   (팝업, 직접 가본 곳)
  B (정리형): 표지 → 파스텔 정보 장 → 마무리       (신메뉴, 신제품, 할인 모음)

사진(photos)은 { "cover": 경로, "1": 경로, "2": 경로 ... } 형태 (숫자 = 몇 번째 내용 장인지).
사진이 없는 장은 글자 중심 레이아웃으로 자동 전환돼요.
"""
from __future__ import annotations

import html
import os
import re
import shutil
from pathlib import Path

from jinja2 import Environment, FileSystemLoader
from markupsafe import Markup

TEMPLATES = Path(__file__).parent / "templates"
PASTELS = [("#FFF6C9", "#FFE15A"), ("#FFE8EF", "#FFB8CC"), ("#E3F6EF", "#9EE6C8"), ("#EAF0FF", "#BFD0FF")]
SERIES_BY_CATEGORY = {"popup": "POP-UP", "food": "NEW MENU", "beauty": "BEAUTY", "sale": "SALE"}


def _env() -> Environment:
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=True)
    env.filters["mark"] = lambda s: Markup(re.sub(r"\[(.+?)\]", r"<em>\1</em>", html.escape(str(s or ""))).replace("\n", "<br>"))
    env.filters["mark_b"] = lambda s: Markup(re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html.escape(str(s or ""))).replace("\n", "<br>"))
    env.filters["strip_mark"] = lambda s: re.sub(r"[\[\]*]", "", str(s or ""))
    return env


def plan(cards: dict, photos: dict[str, str], max_slides: int = 10) -> list[tuple[str, dict]]:
    """원고의 cards 데이터 + 사진 → (장 종류, 데이터) 목록."""
    template = str(cards.get("template", "B")).upper()[:1]
    slides = (cards.get("slides") or [])[: max(1, max_slides - 2)]
    cover = dict(cards.get("cover") or {})
    cover["photo"] = photos.get("cover") or next((photos[k] for k in sorted(photos, key=_slot_order) if k != "cover"), "")
    pages: list[tuple[str, dict]] = [("cover", cover)]
    for i, s in enumerate(slides, 1):
        s = dict(s)
        s["photo"] = photos.get(str(i), "")
        s["no"] = i
        if template == "A" and s["photo"]:
            pages.append(("scene", s))
        else:
            # A형인데 사진이 없거나 B형 → 정보 장 (A형 필드도 B형 필드로 옮겨 담기)
            s.setdefault("label", s.get("title", ""))
            s.setdefault("body", s.get("desc", ""))
            s.setdefault("facts", s.get("meta", []))
            pages.append(("info", s))
    pages.append(("outro", {}))
    return pages


def _slot_order(k: str) -> int:
    return 0 if k == "cover" else int(k) if k.isdigit() else 99


def render(cards: dict, out_dir: Path, photos: dict[str, Path] | None = None, *, accent: str = "#FF5B1F",
           brand: dict | None = None, handle: str = "", issue: str = "", version: int = 1,
           max_slides: int = 10) -> list[Path]:
    from playwright.sync_api import sync_playwright

    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("card_*.jpg"):
        old.unlink()
    rel = {k: os.path.relpath(Path(v), out_dir) for k, v in (photos or {}).items() if v and Path(v).exists()}
    pages = plan(cards, rel, max_slides)
    brand = {"main": "tip", "accent": "off", "tagline": "친구한테만 알려주는 이번 주 꿀정보", "topics": "팝업 · 신메뉴 · 뷰티 · 할인",
             **(brand or {})}
    tpl = _env().get_template("card.html")
    total = len(pages)
    page_file = out_dir / "_page.html"
    paths = []
    with sync_playwright() as p:
        chrome = os.getenv("CHROME_PATH")  # 로컬 테스트용(설치된 크롬 사용). Actions에선 비워둠
        browser = p.chromium.launch(executable_path=chrome) if chrome else p.chromium.launch()
        page = browser.new_page(viewport={"width": 1080, "height": 1350}, device_scale_factor=1)
        info_no = 0
        for i, (kind, s) in enumerate(pages, 1):
            pastel = PASTELS[info_no % len(PASTELS)]
            if kind == "info":
                info_no += 1
            page_file.write_text(tpl.render(kind=kind, s=s, accent=accent, pastel=pastel[0], pastel_deep=pastel[1],
                                            idx=i, total=total, brand=brand, handle=handle, issue=issue),
                                 encoding="utf-8")
            page.goto(page_file.resolve().as_uri(), wait_until="load")
            page.evaluate("document.fonts.ready")
            page.wait_for_timeout(150)
            # 버전을 파일 이름에 넣어야 인스타가 예전 이미지를 캐시에서 가져가지 않아요
            path = out_dir / f"card_v{version}_{i:02d}.jpg"
            page.screenshot(path=str(path), type="jpeg", quality=92, clip={"x": 0, "y": 0, "width": 1080, "height": 1350})
            paths.append(path)
        browser.close()
    page_file.unlink(missing_ok=True)
    return paths


def save_photo(data: bytes, dest: Path, max_side: int = 1600) -> Path:
    """받은 사진을 JPEG로 저장 (너무 크면 줄이고, 휴대폰 사진 회전 정보 반영)."""
    from io import BytesIO
    from PIL import Image, ImageOps
    dest.parent.mkdir(parents=True, exist_ok=True)
    im = ImageOps.exif_transpose(Image.open(BytesIO(data))).convert("RGB")
    im.thumbnail((max_side, max_side))
    im.save(dest, "JPEG", quality=90)
    return dest


def copy_photos(src_dir: Path, dst_dir: Path) -> None:
    if src_dir.exists():
        shutil.copytree(src_dir, dst_dir, dirs_exist_ok=True)
