"""실행 사이의 상태를 data/state.json 에 저장합니다 (GitHub Actions가 매번 커밋)."""
from __future__ import annotations

import json
import time
from pathlib import Path

from .config import DATA

STATE_FILE = DATA / "state.json"
KEEP_DAYS = 45

DEFAULT = {
    "seen": {},            # 기사 키 → 처음 본 시각(epoch). 중복 제안 방지
    "candidates": {},      # 후보 id → 후보 정보
    "basket": [],          # '모음함'에 담은 후보 id (주간 팝업 일정 등 모음 포스트용)
    "posts": {},           # 포스트 id → 생성 결과(경로, 상태)
    "page_hashes": {},     # 공식 페이지 감시용
    "tg_offset": 0,        # 텔레그램 업데이트 오프셋
}


def load() -> dict:
    if STATE_FILE.exists():
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        for k, v in DEFAULT.items():
            data.setdefault(k, json.loads(json.dumps(v)))
        return data
    return json.loads(json.dumps(DEFAULT))


def save(state: dict) -> None:
    prune(state)
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def prune(state: dict) -> None:
    """오래된 기록을 지워 파일이 커지지 않게 합니다."""
    cutoff = time.time() - KEEP_DAYS * 86400
    state["seen"] = {k: t for k, t in state["seen"].items() if t >= cutoff}
    state["candidates"] = {k: c for k, c in state["candidates"].items()
                           if c.get("found_at", 0) >= cutoff or k in state["basket"]}
    state["posts"] = {k: p for k, p in state["posts"].items() if p.get("created_at", 0) >= cutoff}
