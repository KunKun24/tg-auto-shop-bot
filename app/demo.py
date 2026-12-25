# telegram BOT开发认准 @sad1881
"""离线演示：不需要 Bot Token，用假 Telegram 客户端跑一遍完整购买流程。"""
from __future__ import annotations

import os
import sys
import time

from . import pay
from .config import Config
from .core import App
from .db import Store
from .pay import usdt_unit_micro


class SimApi:
    """把机器人发出的内容打印出来，并记录到 self.log。"""

    def __init__(self, echo: bool = True, names: dict | None = None):
        self.echo = echo
        self.names = names or {}
        self.log: list[dict] = []
        self._counter = 1000

    def _out(self, kind: str, chat_id, payload: dict):
        self._counter += 1
        payload = {"kind": kind, "chat_id": chat_id, "message_id": self._counter, **payload}
        self.log.append(payload)
        if self.echo:
            self._print(payload)
        return payload

    def _print(self, item: dict):
        who = self.names.get(item["chat_id"], f"用户{item['chat_id']}")
        title = {
            "send": f"📨 机器人 → {who}",
            "edit": f"✏️ 机器人编辑上一条 → {who}",
            "doc": f"📎 机器人发送文件 → {who}",
        }.get(item["kind"], item["kind"])
        print(f"\n\033[36m{title}\033[0m")
        text = item.get("text") or item.get("caption") or ""
        for line in text.splitlines():
            print("   " + line)
        buttons = (item.get("keyboard") or {}).get("inline_keyboard") or []
        if buttons:
            flat = []
            for row in buttons:
                for b in row:
                    if b.get("url"):
                        flat.append(f"[{b['text']} → {b['url'][:60]}…]")
                    else:
                        flat.append(f"[{b['text']}|{b.get('callback_data')}]")
            print("   " + "  ".join(flat))
        if item.get("url"):
            print(f"   🔗 {item['url']}")

    # ---- 与 TgApi 同签名 ----
    def send_message(self, chat_id, text, keyboard=None, **kw):
        return self._out("send", chat_id, {"text": text, "keyboard": keyboard})

    def edit_message_text(self, chat_id, message_id, text, keyboard=None, **kw):
        return self._out("edit", chat_id, {"text": text, "keyboard": keyboard,
                                           "message_id": message_id})

    def answer_callback_query(self, callback_id, text="", show_alert=False):
        self.answer_callback(callback_id, text, show_alert)

    def answer_callback(self, callback_id, text="", show_alert=False):
        if text and self.echo:
            print(f"   \033[33m(toast) {text}\033[0m")

    def send_document(self, chat_id, file_id, caption=None, **kw):
        return self._out("doc", chat_id, {"file_id": file_id, "caption": caption})

    def send_photo(self, chat_id, photo, caption="", keyboard=None, **kw):
        return self._out("photo", chat_id, {"photo": photo, "caption": caption,
                                            "keyboard": keyboard})

    def send_photo_bytes(self, chat_id, png, caption="", keyboard=None, **kw):
        return self._out("photo", chat_id, {"photo": "<bytes>", "caption": caption,
                                            "keyboard": keyboard})

    def edit_message_media(self, chat_id, message_id, media, keyboard=None, **kw):
        return self._out("photo", chat_id, {"photo": media, "keyboard": keyboard,
                                            "message_id": message_id})

    def send_video(self, chat_id, video, caption="", keyboard=None, **kw):
        return self._out("video", chat_id, {"video": video, "caption": caption,
                                            "keyboard": keyboard})

    def send_media_group(self, chat_id, media, **kw):
        return self._out("album", chat_id, {"media": media})

    def delete_message(self, chat_id, message_id, **kw):
        return True

    def set_message_reaction(self, chat_id, message_id, emoji=None, **kw):
        return True

    def get_updates(self, offset=None, timeout=0):
        return []

    def set_my_commands(self, commands, language_code=None):
        return True


def _upd_msg(uid: int, text: str, chat_id: int | None = None) -> dict:
    chat_id = chat_id or uid
    return {"update_id": 1, "message": {
        "message_id": 1, "date": int(time.time()),
        "chat": {"id": chat_id, "type": "private"},
        "from": {"id": uid, "is_bot": False, "first_name": "买家", "username": "buyer"},
        "text": text,
    }}


def _upd_cb(uid: int, data: str, chat_id: int | None = None, message_id: int = 1) -> dict:
    chat_id = chat_id or uid
    return {"update_id": 2, "callback_query": {
        "id": "cb1",
        "from": {"id": uid, "is_bot": False, "first_name": "买家", "username": "buyer"},
        "data": data,
        "message": {"message_id": message_id, "date": int(time.time()),
                    "chat": {"id": chat_id, "type": "private"}},
    }}


def run_demo() -> int:
    path = os.environ.get("DEMO_DB", "data/demo.db")
    for suffix in ("", "-wal", "-shm"):
        try:
            os.remove(path + suffix)
        except FileNotFoundError:
            pass

    admin_id = 1
    cfg = Config(
        shop_name="自助发卡商店（演示）",
        shop_intro="自动发卡 · 支付后秒发货",
        admin_ids=[admin_id],
        db_path=path,
        public_url="https://shop.example.com",
        epay_gateway="https://pay.example.com",
        epay_pid="1001",
        epay_key="demo_key_123456",
        usdt_address="TXYZdemoAddress9kQ2mQv7R4sJ8pL3nB6cD1fG",
        order_ttl_minutes=30,
    )
    store = Store(path, usdt_unit_fn=lambda c: usdt_unit_micro(c, cfg.cny_per_usdt))
    buyer = 42
    api = SimApi(echo=True, names={buyer: "买家", admin_id: "管理员"})
    app = App(cfg, store, api)
    app.cfg.admin_ids = [999]  # 演示时买家不是管理员

    # ---------------- 备货 ----------------
    pid = store.add_product("旗舰版数字礼包 · 全功能", 2990, "前后端完整源码 + 数据库脚本 + 部署文档 + 一年更新")
    store.add_stock_bulk(pid, [
        "https://files.example.com/demo/001  提取码: demo",
        "https://files.example.com/demo/002  提取码: demo",
        "https://files.example.com/demo/003  提取码: demo",
        "https://files.example.com/demo/004  提取码: demo",
    ])
    pid2 = store.add_product("基础版数字礼包", 990, "核心功能单模块源码")
    store.add_stock_bulk(pid2, ["KEY-BASIC-A1", "KEY-BASIC-A2"])

    print("=" * 66)
    print("Telegram 自助发卡机器人 · 离线演示（不联网，模拟 Telegram 客户端）")
    print("=" * 66)

    print("\n\033[1m【1】用户 /start 打开商店\033[0m")
    app.dispatch(_upd_msg(buyer, "/start"))
    # 第一步是人机验证：离线演示里替用户点对正确答案
    _st = app.store.get_challenge(buyer)
    app.dispatch(_upd_cb(buyer, f"vf:{_st['token']}:{_st['answer']}"))

    print("\n\033[1m【2】点开商品\033[0m")
    app.dispatch(_upd_cb(buyer, f"p:{pid}"))

    print("\n\033[1m【3】点击购买 → 选数量 2\033[0m")
    app.dispatch(_upd_cb(buyer, f"buy:{pid}"))
    app.dispatch(_upd_cb(buyer, f"q:{pid}:2"))

    print("\n\033[1m【4】选支付宝 → 生成订单（库存立即锁定）\033[0m")
    app.dispatch(_upd_cb(buyer, f"pm:{pid}:2:alipay"))
    order = store.recent_orders(1)[0]
    print(f"   DB: 订单 {order['no']} 状态={order['status']} 金额={order['amount_cents']}分 "
          f"剩余可售={store.stock_count(pid)}")

    print("\n\033[1m【5】模拟支付网关异步回调（验签通过 → 自动发货）\033[0m")
    form = {
        "pid": cfg.epay_pid, "trade_no": "EPAY20261111001",
        "out_trade_no": order["no"], "type": "alipay",
        "money": f"{order['amount_cents'] / 100:.2f}",
        "trade_status": "TRADE_SUCCESS", "name": order["product_name"],
    }
    form["sign"] = pay.epay_sign(form, cfg.epay_key)
    form["sign_type"] = "MD5"
    print(f"   回调校验结果 → {app.notify_epay(form)}")
    print(f"   DB: 订单状态={store.order(order['no'])['status']} 剩余可售={store.stock_count(pid)}")

    print("\n\033[1m【6】重复回调（幂等，不会重复发货）\033[0m")
    print(f"   第二次回调 → {app.notify_epay(form)}")
    deliveries = store.conn().execute(
        "SELECT COUNT(*) n FROM deliveries WHERE order_id=?", (order["id"],)
    ).fetchone()["n"]
    print(f"   DB: 该订单发货记录数={deliveries}（应为 2，等于购买数量）")

    print("\n\033[1m【7】用户点「我已完成支付」→ 重新发送卡密\033[0m")
    app.dispatch(_upd_cb(buyer, f"chk:{order['no']}"))

    print("\n\033[1m【8】下第二单：USDT-TRC20\033[0m")
    app.dispatch(_upd_cb(buyer, f"buy:{pid2}"))
    app.dispatch(_upd_cb(buyer, f"q:{pid2}:1"))
    app.dispatch(_upd_cb(buyer, f"pm:{pid2}:1:usdt"))
    uorder = store.recent_orders(1)[0]
    print(f"   DB: 应付 {uorder['amount_micro'] / 1e6:.2f} USDT（含唯一尾数 {uorder['tag_cents']} 分）")

    print("\n\033[1m【9】模拟链上到账（金额精确匹配 → 自动发货）\033[0m")
    tx = {"txid": "a1b2c3d4" * 8, "to": cfg.usdt_address, "from": "TSender",
          "micro": uorder["amount_micro"], "ts_ms": int(time.time() * 1000)}
    print(f"   本轮命中并发货 {app.poll_usdt_once([tx])} 单")
    print(f"   DB: 订单状态={store.order(uorder['no'])['status']}")

    print("\n\033[1m【10】管理员后台\033[0m")
    app.cfg.admin_ids = [admin_id]
    app.dispatch(_upd_msg(admin_id, "/admin"))
    app.dispatch(_upd_msg(admin_id, "/addproduct 至尊版数字礼包 | 59.9 | 完整使用授权"))
    app.dispatch(_upd_msg(admin_id, "/addstock 3 NEW-KEY-001\nNEW-KEY-002"))
    app.dispatch(_upd_msg(admin_id, "/stats"))

    print("\n\033[1m【11】文件/链接型商品：一份内容无限次发货（不限库存）\033[0m")
    app.dispatch(_upd_msg(admin_id, "/addproduct 数字素材包 | 19.9 | 一次上传，无限次卖"))
    pid4 = store.products()[-1]["id"]
    app.dispatch(_upd_msg(admin_id, f"/addstock {pid4} https://files.example.com/demo/SRC 提取码 demo"))
    app.dispatch(_upd_msg(admin_id, f"/unlimited {pid4} on"))
    app.dispatch(_upd_cb(buyer, f"buy:{pid4}"))
    app.dispatch(_upd_cb(buyer, f"q:{pid4}:3"))
    app.dispatch(_upd_cb(buyer, f"pm:{pid4}:3:alipay"))
    o4 = store.recent_orders(1)[0]
    form4 = {
        "pid": cfg.epay_pid, "trade_no": "T" + o4["no"], "out_trade_no": o4["no"],
        "type": "alipay", "money": f"{o4['amount_cents'] / 100:.2f}",
        "trade_status": "TRADE_SUCCESS", "name": o4["product_name"],
    }
    form4["sign"] = pay.epay_sign(form4, cfg.epay_key)
    form4["sign_type"] = "MD5"
    print(f"   回调校验 → {app.notify_epay(form4)}；订单状态={store.order(o4['no'])['status']}")
    print(f"   DB: 卖了 3 份，模板剩余={store.stock_count(pid4)}（仍为 1，可继续无限卖）")

    print("\n" + "=" * 66)
    print("演示结束。数据已写入", path)
    print("=" * 66)
    return 0


if __name__ == "__main__":
    sys.exit(run_demo())
