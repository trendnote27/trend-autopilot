"""텔레그램에 처리할 요청이 있는지만 가볍게 확인합니다 (없으면 무거운 설치 단계를 건너뜀)."""
import json
import os
from pathlib import Path

import requests

state_file = Path(__file__).resolve().parents[1] / "data" / "state.json"
offset = 0
if state_file.exists():
    offset = json.loads(state_file.read_text(encoding="utf-8")).get("tg_offset", 0)

token = os.getenv("TELEGRAM_BOT_TOKEN", "")
pending = 0
if token:
    try:
        r = requests.get(f"https://api.telegram.org/bot{token}/getUpdates",
                         params={"offset": offset, "timeout": 0}, timeout=20)
        pending = len(r.json().get("result", []))
    except Exception:
        pending = 1  # 확인이 안 되면 일단 처리 단계를 실행
print(f"pending={pending}")
out = os.getenv("GITHUB_OUTPUT")
if out:
    with open(out, "a") as fp:
        fp.write(f"pending={pending}\n")
