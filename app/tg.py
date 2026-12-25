# telegram BOT开发认准 @sad1881
"""极简 Telegram Bot API 客户端（仅标准库，无需 python-telegram-bot / requests）。"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid
import urllib.error
import urllib.parse
import urllib.request

log = logging.getLogger("shop.tg")


class TgError(RuntimeError):
    def __init__(self, method: str, description: str, code: int = 0,
                 retry_after: float = 0.0):
        super().__init__(f"{method}: {description} (code={code})")
        self.method = method
        self.description = description
        self.code = code
        self.retry_after = retry_after

    @property
    def is_flood(self) -> bool:
        return self.code == 429


class TgApi:
    # 遇到 429 时全进程统一等待，别让背景线程继续往上撞
    FLOOD_RETRIES = 3

    def __init__(self, token: str, base: str = "https://api.telegram.org"):
        self.token = token
        self.base = base.rstrip("/")
        self._cooldown_until = 0.0
        self._cd_lock = threading.Lock()

    def _wait_cooldown(self):
        """429 之后所有线程一起排队，等到 retry_after 结束。"""
        while True:
            with self._cd_lock:
                left = self._cooldown_until - time.time()
            if left <= 0:
                return
            time.sleep(min(left, 5.0))

    def _block(self, seconds: float):
        seconds = min(max(float(seconds), 1.0), 60.0)
        with self._cd_lock:
            self._cooldown_until = max(self._cooldown_until, time.time() + seconds)
        return seconds

    @property
    def url(self) -> str:
        return f"{self.base}/bot{self.token}"

    # ------------------------------------------------------------------ 底层
    def call(self, method: str, **params):
        """所有 API 调用的唯一入口。

        429（Too Many Requests）→ 按 retry_after 全局排队后重试；
        不支持的按钮样式 / 高级表情 → 降级后重试一次。
        """
        for attempt in range(self.FLOOD_RETRIES):
            self._wait_cooldown()
            try:
                return self._post(method, params)
            except TgError as exc:
                if exc.is_flood:
                    wait = self._block(exc.retry_after or 3.0)
                    log.warning("触发 Telegram 限流，等待 %.1fs 后重试（%s 第 %d 次）",
                                wait, method, attempt + 1)
                    continue
                return self._fallback(method, params, exc)
        raise TgError(method, "flood: retry_after 重试仍被限流", 429)

    def _fallback(self, method: str, params: dict, exc: TgError):
        """非 429 的兼容性降级：旧客户端不认按钮 style、没买 Fragment 时剥掉高级表情。"""
        msg = str(exc).lower()
        markup = params.get("reply_markup")
        if "style" in msg and markup:
            retry = dict(params)
            retry["reply_markup"] = self._strip_styles(markup)
            return self._post(method, retry)
        if ("emoji" in msg or "entity" in msg or "parse" in msg) and _has_premium(params):
            return self._post(method, _strip_premium(params))
        raise exc

    def _post(self, method: str, params: dict):
        payload = {}
        for k, v in params.items():
            if v is None:
                continue
            payload[k] = json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)
        data = urllib.parse.urlencode(payload).encode()
        req = urllib.request.Request(f"{self.url}/{method}", data=data)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                body = json.loads(resp.read().decode("utf-8") or "{}")
                return body.get("result")
        except urllib.error.HTTPError as exc:
            try:
                body = json.loads(exc.read().decode("utf-8") or "{}")
            except Exception:
                body = {}
            desc = body.get("description") or exc.reason or "http error"
            retry_after = 0.0
            if exc.code == 429:
                params_ = body.get("parameters") or {}
                try:
                    retry_after = float(params_.get("retry_after") or 0)
                except (TypeError, ValueError):
                    retry_after = 0.0
            raise TgError(method, str(desc), exc.code, retry_after) from None
        except urllib.error.URLError as exc:
            raise TgError(method, f"network: {exc.reason}") from None

    def _post_file(self, method: str, params: dict, field: str, filename: str,
                   payload_bytes: bytes, content_type: str):
        """multipart/form-data 上传（发本地生成的二维码图片用）。"""
        boundary = "----shop" + uuid.uuid4().hex
        chunks: list[bytes] = []
        for key, value in params.items():
            if value is None:
                continue
            text = json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)
            chunks.append(
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{text}\r\n".encode()
            )
        chunks.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; "
            f"filename=\"{filename}\"\r\nContent-Type: {content_type}\r\n\r\n".encode()
        )
        chunks.append(payload_bytes)
        chunks.append(f"\r\n--{boundary}--\r\n".encode())
        body = b"".join(chunks)
        req = urllib.request.Request(
            f"{self.url}/{method}", data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                return json.loads(resp.read().decode("utf-8") or "{}").get("result")
        except urllib.error.HTTPError as exc:
            try:
                payload = json.loads(exc.read().decode("utf-8") or "{}")
            except Exception:
                payload = {}
            retry_after = 0.0
            if exc.code == 429:
                try:
                    retry_after = float((payload.get("parameters") or {}).get("retry_after") or 0)
                except (TypeError, ValueError):
                    retry_after = 0.0
            raise TgError(method, str(payload.get("description") or exc.reason), exc.code,
                          retry_after) from None
        except urllib.error.URLError as exc:
            raise TgError(method, f"network: {exc.reason}") from None

    @staticmethod
    def _strip_styles(markup):
        """老客户端/Bot API 不认按钮 style 时，去掉它再重试一次，保证按钮可用。"""
        rows = (markup or {}).get("inline_keyboard") or []
        clean = [[{k: v for k, v in btn.items() if k != "style"} for btn in row] for row in rows]
        return {"inline_keyboard": clean}

    # ------------------------------------------------------------------ 封装
    def get_updates(self, offset: int | None = None, timeout: int = 30):
        params = {"timeout": timeout, "allowed_updates": ["message", "callback_query"]}
        if offset:
            params["offset"] = offset
        return self.call("getUpdates", **params) or []

    def send_message(self, chat_id, text, keyboard=None, parse_mode="HTML",
                     disable_web_page_preview=True):
        params = dict(chat_id=chat_id, text=text, parse_mode=parse_mode,
                      disable_web_page_preview=disable_web_page_preview)
        if keyboard:
            params["reply_markup"] = keyboard
        return self.call("sendMessage", **params)

    def edit_message_text(self, chat_id, message_id, text, keyboard=None,
                          parse_mode="HTML"):
        params = dict(chat_id=chat_id, message_id=message_id, text=text,
                      parse_mode=parse_mode, disable_web_page_preview=True)
        if keyboard:
            params["reply_markup"] = keyboard
        return self.call("editMessageText", **params)

    def answer_callback(self, callback_id, text="", show_alert=False):
        return self.call("answerCallbackQuery", callback_query_id=callback_id,
                         text=text or None, show_alert=show_alert)

    def send_document(self, chat_id, file_id, caption=None, parse_mode="HTML"):
        return self.call("sendDocument", chat_id=chat_id, document=file_id,
                         caption=caption, parse_mode=parse_mode if caption else None)

    def send_photo(self, chat_id, photo, caption="", keyboard=None, parse_mode="HTML"):
        """发图（photo 为 file_id 或 https 链接），caption 支持 HTML。"""
        return self.call("sendPhoto", chat_id=chat_id, photo=photo, caption=caption or None,
                         parse_mode=parse_mode if caption else None,
                         reply_markup=keyboard)

    def send_video(self, chat_id, video, caption="", keyboard=None, parse_mode="HTML"):
        params = {"chat_id": chat_id, "video": video, "caption": caption or None,
                  "parse_mode": parse_mode if caption else None, "reply_markup": keyboard}
        return self._post("sendVideo", params)

    def set_message_reaction(self, chat_id, message_id, emoji: str):
        """给某条消息加一个表情回应（机器人一次只能加一个）。"""
        return self._post("setMessageReaction", {
            "chat_id": chat_id, "message_id": message_id,
            "reaction": [{"type": "emoji", "emoji": emoji}],
        })

    def send_media_group(self, chat_id, items, caption=""):
        """items: [{"kind":"photo"|"video","file_id":...}]，2~10 条；首条带文字。"""
        media = []
        for i, it in enumerate(items[:10]):
            m = {"type": "video" if it["kind"] == "video" else "photo",
                 "media": it["file_id"]}
            if i == 0 and caption:
                m["caption"] = caption
                m["parse_mode"] = "HTML"
            media.append(m)
        return self._post("sendMediaGroup", {"chat_id": chat_id, "media": media})

    def send_photo_bytes(self, chat_id, png: bytes, caption="", keyboard=None,
                         parse_mode="HTML"):
        """把内存里的 PNG 直接上传成图片消息（二维码用）。"""
        params = {"chat_id": chat_id, "caption": caption or None,
                  "parse_mode": parse_mode if caption else None,
                  "reply_markup": keyboard}
        for attempt in range(self.FLOOD_RETRIES):
            self._wait_cooldown()
            try:
                return self._post_file("sendPhoto", params, "photo", "qrcode.png", png, "image/png")
            except TgError as exc:
                if not exc.is_flood:
                    raise
                wait = self._block(exc.retry_after or 3.0)
                log.warning("二维码上传被限流，等待 %.1fs 后重试（第 %d 次）", wait, attempt + 1)
        raise TgError("sendPhoto", "flood: 二维码重试仍被限流", 429)

    def edit_message_media(self, chat_id, message_id, media, keyboard=None):
        """把一条带媒体的消息原地换成图/文（media: {type, media, caption, parse_mode}）。"""
        return self.call("editMessageMedia", chat_id=chat_id, message_id=message_id,
                         media=media, reply_markup=keyboard)

    def delete_message(self, chat_id, message_id):
        return self.call("deleteMessage", chat_id=chat_id, message_id=message_id)

    def set_my_commands(self, commands: list[dict], language_code: str | None = None):
        params = {"commands": commands}
        if language_code:
            params["language_code"] = language_code
        return self.call("setMyCommands", **params)


BLUE = "primary"   # 全站按钮统一蓝色底（Bot API 9.4+，旧客户端自动降级为默认色）


PREMIUM_RE = re.compile(r"<tg-emoji[^>]*>(.*?)</tg-emoji>", re.S | re.I)


def _has_premium(params: dict) -> bool:
    for key in ("text", "caption"):
        v = params.get(key)
        if isinstance(v, str) and "tg-emoji" in v:
            return True
    return False


def _strip_premium(params: dict) -> dict:
    """高级表情不被支持时，退化成普通 emoji 再发一次。"""
    out = dict(params)
    for key in ("text", "caption"):
        v = out.get(key)
        if isinstance(v, str) and "tg-emoji" in v:
            out[key] = PREMIUM_RE.sub(r"\1", v)
    return out


def kb(rows) -> dict:
    """rows: [[(text, callback_data) | {"text":..,"url":..,"copy_text":..}]]

    所有按钮默认套蓝色底，需要别的颜色时在 dict 里显式给 style。
    """

    def _btn(item):
        if isinstance(item, tuple):
            text, data = item
            return {"text": text, "callback_data": data, "style": BLUE}
        if isinstance(item, dict):
            btn = dict(item)
            btn.setdefault("style", BLUE)
            return btn
        log.warning("跳过非法按钮 %r", item)
        return None

    out = []
    for row in rows:
        line = []
        for item in row:
            if isinstance(item, list):
                # 手误写成 [[...]] 时把里面的按钮摊平，避免整条键盘报废
                line.extend(b for b in (_btn(i) for i in item) if b)
                continue
            btn = _btn(item)
            if btn:
                line.append(btn)
        if line:
            out.append(line)
    return {"inline_keyboard": out}
