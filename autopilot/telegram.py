"""텔레그램 봇: 후보 알림, 미리보기 전송, 버튼 응답 받기."""
from __future__ import annotations

import json
from pathlib import Path

import requests

from .config import Config


class Telegram:
    def __init__(self, cfg: Config):
        self.token = cfg.secrets.telegram_token
        self.chat_id = str(cfg.secrets.telegram_chat_id)
        if not self.token or not self.chat_id:
            raise RuntimeError("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID가 설정되지 않았어요.")
        self.base = f"https://api.telegram.org/bot{self.token}"

    def _post(self, method: str, data: dict | None = None, files=None, timeout: int = 60) -> dict:
        r = requests.post(f"{self.base}/{method}", data=data, files=files, timeout=timeout)
        res = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if not res.get("ok"):
            print(f"  ! 텔레그램 {method} 실패: {r.status_code} {r.text[:200]}")
        return res

    @staticmethod
    def _kb(buttons: list[list[tuple[str, str]]] | None) -> str | None:
        if not buttons:
            return None
        return json.dumps({"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in buttons]})

    def send(self, text: str, buttons=None, preview: bool = False) -> dict:
        data = {"chat_id": self.chat_id, "text": text[:4000], "parse_mode": "HTML",
                "disable_web_page_preview": not preview}
        kb = self._kb(buttons)
        if kb:
            data["reply_markup"] = kb
        return self._post("sendMessage", data)

    def send_photos(self, paths: list[Path], caption: str = "") -> dict:
        paths = paths[:10]  # 텔레그램 앨범은 최대 10장
        media, files = [], {}
        for i, p in enumerate(paths):
            key = f"f{i}"
            item = {"type": "photo", "media": f"attach://{key}"}
            if i == 0 and caption:
                item["caption"] = caption[:1000]
            media.append(item)
            files[key] = (p.name, open(p, "rb"), "image/jpeg")
        try:
            return self._post("sendMediaGroup", {"chat_id": self.chat_id, "media": json.dumps(media)},
                              files=files, timeout=120)
        finally:
            for f in files.values():
                f[1].close()

    def send_file(self, path: Path, caption: str = "") -> dict:
        with open(path, "rb") as fp:
            return self._post("sendDocument", {"chat_id": self.chat_id, "caption": caption[:1000]},
                              files={"document": (path.name, fp)}, timeout=120)

    def updates(self, offset: int) -> list[dict]:
        r = requests.get(f"{self.base}/getUpdates",
                         params={"offset": offset, "timeout": 0,
                                 "allowed_updates": json.dumps(["message", "callback_query"])}, timeout=30)
        return r.json().get("result", []) if r.ok else []

    def download(self, file_id: str) -> bytes:
        """사용자가 보낸 사진·파일을 내려받습니다 (봇 API 제한: 20MB 이하)."""
        r = requests.get(f"{self.base}/getFile", params={"file_id": file_id}, timeout=30)
        path = r.json().get("result", {}).get("file_path")
        if not path:
            raise RuntimeError("텔레그램에서 이미지를 받지 못했어요")
        f = requests.get(f"https://api.telegram.org/file/bot{self.token}/{path}", timeout=60)
        f.raise_for_status()
        return f.content

    def answer(self, callback_id: str, text: str = "") -> None:
        # 오래된 버튼은 응답 기한이 지나 실패할 수 있지만 무시해도 됩니다
        try:
            requests.post(f"{self.base}/answerCallbackQuery",
                          data={"callback_query_id": callback_id, "text": text[:180]}, timeout=15)
        except requests.RequestException:
            pass

    def clear_buttons(self, message_id: int, note: str = "") -> None:
        self._post("editMessageReplyMarkup", {"chat_id": self.chat_id, "message_id": message_id,
                                              "reply_markup": json.dumps({"inline_keyboard": []})})
        if note:
            self._post("sendMessage", {"chat_id": self.chat_id, "text": note,
                                       "reply_to_message_id": message_id})
