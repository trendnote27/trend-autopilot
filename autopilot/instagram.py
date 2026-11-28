"""인스타그램 카드뉴스(캐러셀) 발행 — Instagram API with Instagram Login.

순서: 이미지마다 컨테이너 생성 → 캐러셀 컨테이너 생성 → 발행
이미지는 인스타그램 서버가 가져갈 수 있는 '공개 주소(JPEG)'여야 합니다.
"""
from __future__ import annotations

import time

import requests

from .config import Config


class Instagram:
    def __init__(self, cfg: Config):
        self.base = cfg.get("instagram.api_base", "https://graph.instagram.com/v25.0").rstrip("/")
        self.user = cfg.secrets.ig_user_id
        self.token = cfg.secrets.ig_token
        self.ai_label = bool(cfg.get("instagram.ai_label", False))
        if not self.user or not self.token:
            raise RuntimeError("IG_USER_ID / IG_ACCESS_TOKEN이 설정되지 않았어요.")

    def _post(self, path: str, data: dict) -> dict:
        data = {**data, "access_token": self.token}
        r = requests.post(f"{self.base}/{path}", data=data, timeout=60)
        res = r.json()
        if "error" in res:
            raise RuntimeError(f"인스타 API 오류: {res['error'].get('message')}")
        return res

    def _get(self, path: str, params: dict) -> dict:
        r = requests.get(f"{self.base}/{path}", params={**params, "access_token": self.token}, timeout=30)
        return r.json()

    def _wait(self, container_id: str, tries: int = 20) -> None:
        for _ in range(tries):
            st = self._get(container_id, {"fields": "status_code"}).get("status_code")
            if st == "FINISHED":
                return
            if st in ("ERROR", "EXPIRED"):
                raise RuntimeError(f"인스타 컨테이너 상태: {st}")
            time.sleep(3)
        raise RuntimeError("인스타 이미지 처리 시간이 너무 오래 걸려요")

    def publish_carousel(self, image_urls: list[str], caption: str) -> str:
        if len(image_urls) < 2:
            raise ValueError("캐러셀은 이미지 2장 이상이 필요해요")
        children = []
        for url in image_urls[:10]:
            res = self._post(f"{self.user}/media", {"image_url": url, "is_carousel_item": "true"})
            children.append(res["id"])
        for cid in children:
            self._wait(cid)
        data = {"media_type": "CAROUSEL", "children": ",".join(children), "caption": caption[:2200]}
        if self.ai_label:
            data["is_ai_generated"] = "true"
        carousel = self._post(f"{self.user}/media", data)["id"]
        self._wait(carousel)
        media_id = self._post(f"{self.user}/media_publish", {"creation_id": carousel})["id"]
        link = self._get(media_id, {"fields": "permalink"}).get("permalink", "")
        return link or media_id

    def quota(self) -> dict:
        return self._get(f"{self.user}/content_publishing_limit", {"fields": "quota_usage,config"})

    def refresh_token(self) -> dict:
        """장기 토큰(60일) 연장. 만료 전에 주기적으로 호출해야 합니다."""
        r = requests.get("https://graph.instagram.com/refresh_access_token",
                         params={"grant_type": "ig_refresh_token", "access_token": self.token}, timeout=30)
        return r.json()


def check_public(urls: list[str]) -> list[str]:
    """인스타가 가져가기 전에 이미지 주소가 실제로 열리는지 확인."""
    bad = []
    for u in urls:
        try:
            r = requests.head(u, timeout=15, allow_redirects=True)
            if r.status_code != 200:
                bad.append(f"{u} ({r.status_code})")
        except requests.RequestException as e:
            bad.append(f"{u} ({e.__class__.__name__})")
    return bad
