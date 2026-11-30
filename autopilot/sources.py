"""뉴스 RSS와 공식 페이지에서 새 소식을 가져옵니다.

여기서 가져오는 건 '어떤 소식이 있는지(제목·링크·날짜)' 뿐입니다.
원고는 사용자가 고른 기사·공식 페이지의 사실 정보만 바탕으로 새로 작성합니다.
"""
from __future__ import annotations

import hashlib
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qs, quote_plus, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9"})
PAUSE = 1.2  # 요청 사이 쉬는 시간(초) — 사이트에 부담 주지 않도록


@dataclass
class Item:
    title: str
    link: str
    source: str = ""
    published: float = 0.0          # epoch
    summary: str = ""
    origin: str = ""                # bing / google / watch
    query_category: str = ""        # 어떤 카테고리 검색어로 찾았는지
    brands: list = field(default_factory=list)

    @property
    def key(self) -> str:
        norm = re.sub(r"[\W_]+", "", self.title.lower())[:40]
        return hashlib.sha1(norm.encode()).hexdigest()[:12]


def _clean(text: str) -> str:
    text = BeautifulSoup(text or "", "html.parser").get_text(" ")
    return re.sub(r"\s+", " ", text).strip()


def _date(s: str) -> float:
    try:
        d = parsedate_to_datetime(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.timestamp()
    except Exception:
        return time.time()


def _get(url: str, timeout: int = 15) -> requests.Response | None:
    try:
        r = SESSION.get(url, timeout=timeout)
        time.sleep(PAUSE)
        if r.status_code == 200:
            return r
        print(f"    ! {r.status_code} {url[:90]}")
    except requests.RequestException as e:
        print(f"    ! 요청 실패: {e.__class__.__name__} {url[:90]}")
    return None


def parse_rss(xml_text: str, origin: str) -> list[Item]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    out = []
    for it in root.iter("item"):
        def t(tag):
            el = it.find(tag)
            return el.text if el is not None and el.text else ""
        title = _clean(t("title"))
        link = t("link").strip()
        source = ""
        for child in it:
            if child.tag.lower().endswith("source"):
                source = _clean(child.text or "")
        if origin == "google" and " - " in title:
            # 구글 뉴스 제목 끝의 " - 언론사" 분리
            title, _, src = title.rpartition(" - ")
            source = source or src
        if origin == "bing":
            link = _bing_direct(link)
        out.append(Item(title=title, link=link, source=source,
                        published=_date(t("pubDate")), summary=_clean(t("description"))[:300],
                        origin=origin))
    return out


def _bing_direct(link: str) -> str:
    """빙 RSS 링크(apiclick.aspx?...&url=원문)에서 원문 주소를 꺼냅니다."""
    try:
        qs = parse_qs(urlparse(link).query)
        if "url" in qs:
            return qs["url"][0]
    except Exception:
        pass
    return link


def bing_news(query: str) -> list[Item]:
    url = f"https://www.bing.com/news/search?q={quote_plus(query)}&format=rss&setlang=ko-KR&cc=KR"
    r = _get(url)
    return parse_rss(r.text, "bing") if r else []


LOGIN_HOSTS = ("instagram.com", "facebook.com", "tiktok.com", "threads.net", "threads.com", "x.com/", "twitter.com")


def web_search(query: str, limit: int = 3) -> list[Item]:
    """일반 웹 검색 (브랜드 공식 홈페이지·이벤트 페이지 등). 로그인이 필요한 SNS 주소는 뺍니다."""
    url = f"https://www.bing.com/search?q={quote_plus(query)}&format=rss&setlang=ko-KR&cc=KR"
    r = _get(url)
    items = parse_rss(r.text, "web") if r else []
    items = [it for it in items if it.link.startswith("http") and not any(h in it.link for h in LOGIN_HOSTS)]
    return items[:limit]


def google_news(query: str, days: int = 3) -> list[Item]:
    url = (f"https://news.google.com/rss/search?q={quote_plus(query + f' when:{days}d')}"
           f"&hl=ko&gl=KR&ceid=KR:ko")
    r = _get(url)
    return parse_rss(r.text, "google") if r else []


# ── 공식 페이지 변경 감지 ─────────────────────────────

def page_links(url: str) -> dict[str, str]:
    """페이지 안의 링크 제목 → 주소. 신메뉴/이벤트 목록 페이지에서 새 글을 찾는 데 씁니다."""
    r = _get(url)
    if not r:
        return {}
    soup = BeautifulSoup(r.text, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header"]):
        tag.decompose()
    links = {}
    for a in soup.find_all("a"):
        text = re.sub(r"\s+", " ", a.get_text(" ")).strip()
        if 4 <= len(text) <= 80 and a.get("href") and not a["href"].startswith(("javascript", "#")):
            links[text] = urljoin(url, a["href"])
    # 링크가 거의 없으면(자바스크립트로 그리는 페이지) 이미지 alt 텍스트라도 사용
    if len(links) < 3:
        for img in soup.find_all("img"):
            alt = (img.get("alt") or "").strip()
            if 4 <= len(alt) <= 80:
                links[alt] = url
    return links


def watch_page(url: str, previous: list[str] | None) -> tuple[list[Item], list[str]]:
    """이전에 본 링크 목록과 비교해 새로 생긴 항목만 돌려줍니다. 처음엔 기준점만 저장."""
    links = page_links(url)
    if not links:
        return [], previous or []
    current = sorted(links)
    if previous is None:
        return [], current
    prev = set(previous)
    new = [Item(title=t, link=links[t], source=urlparse(url).netloc, published=time.time(),
                origin="watch") for t in current if t not in prev]
    return new, current


# ── 원문 본문 추출 (원고 작성용) ───────────────────────

def fetch_article(url: str, limit: int = 12000) -> str:
    r = _get(url, timeout=20)
    if not r:
        return ""
    r.encoding = r.apparent_encoding or r.encoding
    soup = BeautifulSoup(r.text, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header", "aside", "form", "iframe"]):
        tag.decompose()
    container = soup.find("article") or soup.find(id=re.compile("article|content|news", re.I)) or soup.body
    if container is None:
        return ""
    paras = [re.sub(r"\s+", " ", p.get_text(" ")).strip() for p in container.find_all(["p", "li", "div"])]
    paras = [p for p in paras if 30 <= len(p) <= 1200]
    # div 중첩으로 같은 문장이 반복되는 것 제거
    seen, body = set(), []
    for p in paras:
        if p not in seen and not any(p in s for s in seen):
            seen.add(p)
            body.append(p)
    text = "\n".join(body)
    if len(text) < 200:
        text = re.sub(r"\s+", " ", container.get_text(" ")).strip()
    return text[:limit]


# ── 공식 페이지 대표 이미지 (브랜드 공식 페이지에서만 사용) ──────────

def og_image(url: str) -> bytes | None:
    """페이지의 대표 이미지(og:image)를 내려받습니다. 뉴스 기사 사진에는 쓰지 않아요."""
    r = _get(url)
    if not r:
        return None
    soup = BeautifulSoup(r.text, "html.parser")
    tag = soup.find("meta", property="og:image") or soup.find("meta", attrs={"name": "twitter:image"})
    src = tag.get("content") if tag else None
    if not src:
        return None
    img = _get(urljoin(url, src), timeout=20)
    if not img or not img.headers.get("content-type", "").startswith("image/") or len(img.content) < 15_000:
        return None  # 아이콘처럼 너무 작은 이미지는 제외
    return img.content
