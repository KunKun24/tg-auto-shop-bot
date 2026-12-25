# telegram BOT开发认准 @sad1881
"""HTTP 侧：支付异步回调 + 健康检查 + 支付完成落地页。"""
from __future__ import annotations

import json
import logging
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

log = logging.getLogger("shop.http")

DONE_PAGE = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>支付完成</title>
<style>body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
background:#0f1115;color:#e7e9ee;font-family:-apple-system,"PingFang SC",sans-serif}}
.card{{text-align:center;padding:40px 28px;max-width:420px}}
h1{{font-size:22px;margin:0 0 12px}}p{{color:#9aa3b2;line-height:1.7;margin:0 0 18px}}
.badge{{font-size:40px}}a{{display:inline-block;margin-top:8px;padding:12px 22px;border-radius:10px;
background:#2f6bff;color:#fff;text-decoration:none;font-weight:600}}</style></head>
<body><div class="card"><div class="badge">✅</div><h1>支付已完成</h1>
<p>请返回 Telegram 查看发货信息。<br>若 1 分钟内未收到，请回到机器人点「我已完成支付」。</p>
<a href="https://t.me/">返回 Telegram</a></div></body></html>"""


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        server_version = "ShopBot/1.0"

        def log_message(self, fmt, *args):
            log.info("%s - %s", self.address_string(), fmt % args)

        # ------------------------------------------------------------ 输出
        def _send(self, code: int, body: str, ctype: str = "text/plain; charset=utf-8"):
            raw = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _form(self) -> dict:
            parsed = urllib.parse.urlparse(self.path)
            form = dict(urllib.parse.parse_qsl(parsed.query, keep_blank_values=True))
            if self.command == "POST":
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    length = 0
                raw = self.rfile.read(min(length, 1_000_000)).decode("utf-8", "replace")
                ctype = (self.headers.get("Content-Type") or "").lower()
                if "json" in ctype:
                    try:
                        form.update(json.loads(raw or "{}"))
                    except json.JSONDecodeError:
                        pass
                else:
                    form.update(dict(urllib.parse.parse_qsl(raw, keep_blank_values=True)))
            return form

        # ------------------------------------------------------------ 路由
        def do_GET(self):
            path = urllib.parse.urlparse(self.path).path
            try:
                if path == "/health":
                    s = app.store.stats()
                    self._send(200, json.dumps({"ok": True, "pending": s["pending"],
                                                "delivered": s["delivered_count"]}),
                               "application/json; charset=utf-8")
                elif path == "/done":
                    self._send(200, DONE_PAGE, "text/html; charset=utf-8")
                elif path == "/":
                    self._send(200, f"<meta charset=utf-8><h3>{app.cfg.shop_name}</h3>"
                                    "<p>请在 Telegram 中下单。</p>", "text/html; charset=utf-8")
                elif path == "/epay/notify":
                    self._notify()
                else:
                    self._send(404, "not found")
            except Exception:
                log.exception("GET %s 处理失败", path)
                self._send(500, "error")

        def do_POST(self):
            path = urllib.parse.urlparse(self.path).path
            try:
                if path == "/epay/notify":
                    self._notify()
                else:
                    self._send(404, "not found")
            except Exception:
                log.exception("POST %s 处理失败", path)
                self._send(500, "error")

        def _notify(self):
            form = self._form()
            result = app.notify_epay(form)
            log.info("epay notify %s -> %s", form.get("out_trade_no"), result)
            self._send(200, result)

    return Handler


def start_server(app, host: str = "0.0.0.0", port: int = 8080) -> ThreadingHTTPServer:
    httpd = ThreadingHTTPServer((host, port), make_handler(app))
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, name="http", daemon=True).start()
    log.info("HTTP 监听 %s:%s（回调 /epay/notify）", host, port)
    return httpd
