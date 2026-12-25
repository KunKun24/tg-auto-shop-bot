# telegram BOT开发认准 @sad1881
"""离线单元测试：不联网，用假 Telegram 客户端驱动完整业务流程。

运行： python3 -m tests.test_shop   或   python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.config import Config                       # noqa: E402
from app.core import App                            # noqa: E402
from app.db import Store, now                       # noqa: E402
from app import pay as pay_mod
from app import ui                       # noqa: E402
from app.pay import (epay_sign, epay_verify, match_usdt_payment,  # noqa: E402
                     money_to_cents, usdt_unit_micro)


class FakeApi:
    """记录所有出站内容；events 按发生顺序保存（编辑与发送同等对待）。"""

    def __init__(self):
        self.events: list[dict] = []
        self.docs: list[dict] = []
        self.toasts: list[str] = []
        self.reactions: list[dict] = []

    def _add(self, kind, chat_id, text, kb=None, **extra):
        self.events.append({"kind": kind, "chat": chat_id, "text": text, "kb": kb, **extra})

    def send_message(self, chat_id, text, keyboard=None, **kw):
        self._add("send", chat_id, text, keyboard)
        return {"message_id": len(self.events)}

    def set_message_reaction(self, chat_id, message_id, emoji, **kw):
        self.reactions.append({"chat": chat_id, "message_id": message_id, "emoji": emoji})
        return True

    def edit_message_text(self, chat_id, message_id, text, keyboard=None, **kw):
        self._add("edit", chat_id, text, keyboard, message_id=message_id)

    def answer_callback(self, cid, text="", show_alert=False):
        self.toasts.append(text or "")

    def answer_callback_query(self, cid, text="", show_alert=False):
        self.toasts.append(text or "")

    def send_document(self, chat_id, file_id, caption=None, **kw):
        self.docs.append({"chat": chat_id, "file": file_id, "caption": caption})

    def send_media_group(self, chat_id, items, caption=""):
        self._add("album", chat_id, caption, None, items=[dict(i) for i in items])

    def send_video(self, chat_id, video, caption="", keyboard=None, **kw):
        self._add("video", chat_id, caption, keyboard, file=video)

    def send_photo_bytes(self, chat_id, png: bytes, caption="", keyboard=None, **kw):
        self._add("qr", chat_id, caption, keyboard, png_len=len(png))
        return {"message_id": len(self.events)}

    def send_photo(self, chat_id, photo, caption="", keyboard=None, **kw):
        self._add("photo", chat_id, caption, keyboard, photo=photo)

    def edit_message_media(self, chat_id, message_id, media, keyboard=None):
        self._add("edit_media", chat_id, media.get("caption", ""), keyboard,
                  message_id=message_id, photo=media.get("media"))

    def delete_message(self, chat_id, message_id):
        self._add("delete", chat_id, "", None, message_id=message_id)

    def get_updates(self, offset=None, timeout=0):
        return []

    def set_my_commands(self, commands):
        return True

    def last(self, chat=None, kind=None) -> str:
        for e in reversed(self.events):
            if chat is not None and e["chat"] != chat:
                continue
            if kind and e["kind"] != kind:
                continue
            return e["text"]
        return ""

    def last_kb(self, chat=None) -> dict:
        for e in reversed(self.events):
            if chat is None or e["chat"] == chat:
                return e.get("kb") or {}
        return {}

    @property
    def sends(self):
        return [e for e in self.events if e["kind"] == "send"]


def msg_update(uid: int, text: str) -> dict:
    return {"update_id": 1, "message": {
        "message_id": 1, "date": int(time.time()),
        "chat": {"id": uid, "type": "private"},
        "from": {"id": uid, "first_name": "T", "username": "tester"},
        "text": text,
    }}


def photo_update(uid: int, file_id: str = "PHOTO_BIG", caption: str = "") -> dict:
    return {"update_id": 3, "message": {
        "message_id": 2, "date": int(time.time()),
        "chat": {"id": uid, "type": "private"},
        "from": {"id": uid, "first_name": "T", "username": "tester"},
        "caption": caption,
        "photo": [{"file_id": "PHOTO_SMALL", "width": 90, "height": 90},
                  {"file_id": file_id, "width": 800, "height": 800}],
    }}


def doc_update(uid: int, file_id: str = "DOC1", name: str = "bundle.zip") -> dict:
    return {"update_id": 4, "message": {
        "message_id": 3, "date": int(time.time()),
        "chat": {"id": uid, "type": "private"},
        "from": {"id": uid, "first_name": "T", "username": "tester"},
        "document": {"file_id": file_id, "file_name": name, "file_size": 12345},
    }}


def cb_update(uid: int, data: str) -> dict:
    return {"update_id": 2, "callback_query": {
        "id": "cb", "from": {"id": uid, "first_name": "T", "username": "tester"},
        "data": data,
        "message": {"message_id": 7, "date": int(time.time()),
                    "chat": {"id": uid, "type": "private"}},
    }}


class ShopCase(unittest.TestCase):
    BUYER = 42
    ADMIN = 999
    KEY = "test_key_9f2c"

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="shopbot-test-")
        self.cfg = Config(
            admin_ids=[self.ADMIN],
            shop_name="测试小店",
            bot_username="test_bot",
            support_contact="@test_support",
            db_path=os.path.join(self.tmp, "shop.db"),
            public_url="https://shop.test",
            epay_gateway="https://pay.test",
            epay_pid="1001",
            epay_key=self.KEY,
            usdt_address="TTestAddress1234567890",
            cny_per_usdt=7.2,
        )
        self.cfg.verify_new_users = False
        self.store = Store(self.cfg.db_path,
                           usdt_unit_fn=lambda c: usdt_unit_micro(c, self.cfg.cny_per_usdt))
        self.api = FakeApi()
        self.app = App(self.cfg, self.store, self.api)
        # 默认让 mapi 失败，测试不联网；需要二维码的用例自己替换返回值
        self._real_mapi = pay_mod.epay_mapi
        self.mapi_result = (None, "offline-test")
        pay_mod.epay_mapi = lambda cfg, order, client_ip="": self.mapi_result
        self.pid = self.store.add_product("源码A", 2990, "完整源码")
        self.store.add_stock_bulk(self.pid, ["KEY-1", "KEY-2", "KEY-3"])

    def tearDown(self):
        pay_mod.epay_mapi = self._real_mapi
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---------------------------------------------------------------- 工具
    def ensure_user(self, uid):
        """让某个 uid 变成「已通过验证的老用户」，方便用例直接测别的逻辑。"""
        if not self.store.has_user(uid):
            self.store.touch_user(uid, f"u{uid}", f"u{uid}")
            self.store.set_user_verified(uid)
        return uid

    def buy(self, pid=None, qty=1, method="alipay", buyer=None):
        pid = pid or self.pid
        buyer = self.ensure_user(buyer or self.BUYER)
        self.app.dispatch(cb_update(buyer, f"p:{pid}"))
        self.app.dispatch(cb_update(buyer, f"buy:{pid}"))
        self.app.dispatch(cb_update(buyer, f"q:{pid}:{qty}"))
        self.app.dispatch(cb_update(buyer, f"pm:{pid}:{qty}:{method}"))
        return self.store.recent_orders(1)[0]

    def epay_form(self, order, **override):
        form = {
            "pid": self.cfg.epay_pid, "trade_no": "T" + order["no"],
            "out_trade_no": order["no"], "type": "alipay",
            "money": f"{order['amount_cents'] / 100:.2f}",
            "trade_status": "TRADE_SUCCESS", "name": order["product_name"],
        }
        form.update(override)
        form["sign"] = epay_sign(form, self.KEY)
        form["sign_type"] = "MD5"
        return form

    # ---------------------------------------------------------------- 目录/下单
    def test_catalog_shows_products_and_stock(self):
        self.app.dispatch(msg_update(self.BUYER, "/start"))
        text = self.api.last(self.BUYER)
        # 首页只显示店铺介绍，商品在下方蓝色按钮里
        self.assertIn("测试小店", text)
        buttons = [b for row in self.api.last_kb(self.BUYER)["inline_keyboard"] for b in row]
        labels = " ".join(b["text"] for b in buttons)
        self.assertIn("编号1-源码A-点击看UI", labels)
        self.assertNotIn("售罄", labels)
        self.assertTrue(all(b.get("style") == "primary" for b in buttons[:1]),
                        "商品按钮应为蓝色")

    def test_full_purchase_and_delivery(self):
        order = self.buy(qty=2)
        self.assertEqual(order["status"], "pending")
        self.assertEqual(order["amount_cents"], 5980)
        self.assertEqual(self.store.stock_count(self.pid), 1, "下单应锁定库存")

        pay_msg = self.api.last(self.BUYER)
        self.assertIn("订单已创建", pay_msg)
        urls = [b.get("url", "") for row in self.api.last_kb(self.BUYER).get("inline_keyboard", [])
                for b in row]
        self.assertTrue(any("submit.php?" in u for u in urls), urls)

        self.assertEqual(self.app.notify_epay(self.epay_form(order)), "success")
        self.assertEqual(self.store.order(order["no"])["status"], "delivered")
        delivered = self.api.last(self.BUYER)
        self.assertIn("已自动发货", delivered)
        self.assertIn("KEY-1", delivered)
        self.assertIn("KEY-2", delivered)
        self.assertNotIn("KEY-3", delivered)
        self.assertEqual(self.store.stock_count(self.pid), 1)

    def test_duplicate_notify_is_idempotent(self):
        order = self.buy(qty=2)
        form = self.epay_form(order)
        self.app.notify_epay(form)
        before = len(self.api.sends)
        self.assertEqual(self.app.notify_epay(form), "success")
        self.assertEqual(len(self.api.sends), before, "重复回调不应重复发货")
        rows = self.store.conn().execute(
            "SELECT COUNT(*) n FROM deliveries WHERE order_id=?", (order["id"],)
        ).fetchone()
        self.assertEqual(rows["n"], 2)

    def test_bad_signature_rejected(self):
        order = self.buy()
        form = self.epay_form(order)
        form["sign"] = "deadbeef" * 4
        self.assertEqual(self.app.notify_epay(form), "fail")
        self.assertEqual(self.store.order(order["no"])["status"], "pending")

    def test_amount_mismatch_rejected(self):
        order = self.buy()
        form = self.epay_form(order, money="0.01")
        self.assertEqual(self.app.notify_epay(form), "fail")
        self.assertEqual(self.store.order(order["no"])["status"], "pending")

    def test_out_of_stock(self):
        first = self.buy(qty=2)                 # 只剩 1 件
        self.assertEqual(self.store.order(first["no"])["status"], "pending")
        n_orders = len(self.store.recent_orders(50))
        self.buy(qty=2)                        # 再买 2 件应失败
        self.assertIn("库存不足", self.api.last(self.BUYER))
        self.assertEqual(len(self.store.recent_orders(50)), n_orders, "不应产生新订单")

    def test_expired_order_releases_stock(self):
        order = self.buy(qty=2)
        self.assertEqual(self.store.stock_count(self.pid), 1)
        self.store.conn().execute("UPDATE orders SET expires_at=? WHERE id=?",
                                  (now() - 10, order["id"]))
        expired = self.store.expire_due()
        self.assertIn(order["no"], expired)
        self.assertEqual(self.store.order(order["no"])["status"], "expired")
        self.assertEqual(self.store.stock_count(self.pid), 3, "过期应释放库存")

    def test_late_payment_after_expiry_still_delivers(self):
        order = self.buy(qty=2)
        self.store.conn().execute("UPDATE orders SET expires_at=? WHERE id=?",
                                  (now() - 10, order["id"]))
        self.store.expire_due()
        self.assertEqual(self.app.notify_epay(self.epay_form(order)), "success")
        self.assertEqual(self.store.order(order["no"])["status"], "delivered")

    def test_paid_but_out_of_stock_flagged(self):
        order = self.buy(qty=3)                 # 全部锁定
        self.store.conn().execute("UPDATE orders SET expires_at=? WHERE id=?",
                                  (now() - 10, order["id"]))
        self.store.expire_due()                 # 释放 3 件
        other = self.buy(qty=3)                 # 别人买走
        self.assertIsNotNone(other["id"])
        self.assertEqual(self.app.notify_epay(self.epay_form(order)), "success")
        self.assertEqual(self.store.order(order["no"])["status"], "paid_no_stock")
        self.assertIn("缺货", self.api.last(self.ADMIN) if self.api.last(self.ADMIN) else "")

    # ---------------------------------------------------------------- USDT
    def test_usdt_order_amount_has_unique_tag(self):
        o1 = self.buy(method="usdt")
        o2 = self.buy(method="usdt", buyer=43)
        self.assertEqual(o1["pay_method"], "usdt")
        self.assertNotEqual(o1["amount_micro"], o2["amount_micro"], "尾数必须唯一")
        self.assertEqual(o1["amount_micro"] // 1_000_000, 4)  # 29.9/7.2≈4.15
        self.assertIn("USDT", self.api.last(self.BUYER))

    def test_usdt_watcher_delivers_on_exact_amount(self):
        order = self.buy(method="usdt")
        tx = {"txid": "tx-0001", "to": self.cfg.usdt_address, "from": "sender",
              "micro": order["amount_micro"], "ts_ms": int(time.time() * 1000)}
        self.assertEqual(self.app.poll_usdt_once([tx]), 1)
        self.assertEqual(self.store.order(order["no"])["status"], "delivered")
        self.assertIn("KEY-1", self.api.last(self.BUYER))

    def test_usdt_wrong_amount_or_address_ignored(self):
        order = self.buy(method="usdt")
        wrong_amount = {"txid": "x1", "to": self.cfg.usdt_address, "micro": order["amount_micro"] + 1,
                        "ts_ms": 1}
        wrong_addr = {"txid": "x2", "to": "TElsewhere", "micro": order["amount_micro"], "ts_ms": 2}
        self.assertEqual(self.app.poll_usdt_once([wrong_amount, wrong_addr]), 0)
        self.assertEqual(self.store.order(order["no"])["status"], "pending")

    def test_usdt_same_txid_not_reused(self):
        order = self.buy(method="usdt")
        tx = {"txid": "tx-dup", "to": self.cfg.usdt_address, "micro": order["amount_micro"],
              "ts_ms": 1}
        self.assertEqual(self.app.poll_usdt_once([tx]), 1)
        order2 = self.buy(method="usdt", buyer=44)
        # 同一 txid 不应再匹配到新订单（金额不同也不行）
        self.assertEqual(self.app.poll_usdt_once([tx]), 0)
        self.assertEqual(self.store.order(order2["no"])["status"], "pending")

    def test_match_usdt_payment_pure(self):
        orders = [{"no": "A", "amount_micro": 12340000, "created_at": 1},
                  {"no": "B", "amount_micro": 56780000, "created_at": 2}]
        txs = [{"txid": "t1", "to": "ADDR", "micro": 1, "ts_ms": 5},
               {"txid": "t2", "to": "ADDR", "micro": 56780000, "ts_ms": 6}]
        order, tx = match_usdt_payment(txs, orders, "ADDR", set())
        self.assertEqual(order["no"], "B")
        self.assertEqual(tx["txid"], "t2")
        self.assertIsNone(match_usdt_payment(txs, orders, "ADDR", {"t2"})[0])

    # ---------------------------------------------------------------- 管理
    def test_admin_commands(self):
        self.app.dispatch(msg_update(self.ADMIN, "/admin"))
        self.assertIn("管理后台", self.api.last(self.ADMIN))
        self.app.dispatch(msg_update(self.ADMIN, "/addproduct 源码B | 99.5 | 高级版"))
        self.assertIn("已创建商品 2", self.api.last(self.ADMIN))
        new_pid = 2
        self.app.dispatch(msg_update(self.ADMIN, f"/addstock {new_pid} B-1\nB-2\nB-3"))
        self.assertIn("补充 3 条", self.api.last(self.ADMIN))
        self.assertEqual(self.store.stock_count(new_pid), 3)
        p = self.store.product(new_pid)
        self.assertEqual(p["price_cents"], 9950)

    def test_admin_manual_confirm_and_resend(self):
        order = self.buy()
        self.app.dispatch(cb_update(self.ADMIN, f"adm:pay:{order['no']}"))
        self.assertEqual(self.store.order(order["no"])["status"], "delivered")
        self.assertIn("已确认并发货", self.api.toasts[-1])
        n = len(self.api.sends)
        self.app.dispatch(cb_update(self.ADMIN, f"adm:resend:{order['no']}"))
        self.assertGreater(len(self.api.sends), n)

    def test_non_admin_blocked(self):
        self.app.dispatch(msg_update(self.BUYER, "/admin"))
        self.assertIn("仅管理员", self.api.last(self.BUYER))

    def test_file_delivery(self):
        pid2 = self.store.add_product("文件版", 5000, "只发文件")
        self.store.add_stock(pid2, "file", "FILE_ID_ABC", "源码.zip")
        order, err = self.store.create_order(self.BUYER, "tester", pid2, 1, "manual", 30)
        self.assertIsNone(err)
        self.app.dispatch(cb_update(self.ADMIN, f"adm:pay:{order['no']}"))
        # 先发文字汇总，再补发文件
        self.assertTrue(any("FILE_ID_ABC" == d["file"] for d in self.api.docs))
        self.assertIn("已单独发送", self.api.last(self.BUYER))

    def test_uploading_file_auto_enables_unlimited(self):
        pid2 = self.store.add_product("上传测试", 1000, "")
        up = {"update_id": 3, "message": {
            "message_id": 5, "date": int(time.time()),
            "chat": {"id": self.ADMIN, "type": "private"},
            "from": {"id": self.ADMIN, "first_name": "A", "username": "admin"},
            "document": {"file_id": "FID_X", "file_name": "bundle.zip"},
            "caption": f"/addstock {pid2}",
        }}
        self.app.dispatch(up)
        self.assertEqual(self.store.product(pid2)["unlimited"], 1)
        self.assertIn("不限量", self.api.last(self.ADMIN))

    def test_qty_has_no_upper_limit(self):
        pid = self.store.add_product("不限量大单", 100, "x")
        self.store.add_stock(pid, "text", "K")
        self.store.set_product_unlimited(pid, True)
        order, err = self.store.create_order(self.BUYER, "u", pid, 500, "manual", 30)
        self.assertIsNone(err)
        self.assertEqual(order["qty"], 500)
        # 显式配置上限时仍然生效
        _, err2 = self.store.create_order(self.BUYER, "u", pid, 4, "manual", 30, max_qty=3)
        self.assertEqual(err2, "数量需在 1 ~ 3 之间")

    def test_unlimited_toggle_and_qty_beyond_stock(self):
        pid2 = self.store.add_product("文件版2", 5000, "只发文件")
        self.store.add_stock(pid2, "file", "FILE_ONE", "src.zip")
        self.app.dispatch(msg_update(self.ADMIN, f"/unlimited {pid2} on"))
        self.assertIn("不限量", self.api.last(self.ADMIN))
        # 模板只有 1 份，但允许买 3 份
        order = self.buy(pid2, qty=3)
        self.assertEqual(order["qty"], 3)
        ok, items, why = self.store.fulfill(order["id"])
        self.assertTrue(ok)
        self.assertEqual(len(items), 3)
        self.assertEqual({it["content"] for it in items}, {"FILE_ONE"})
        self.assertEqual(self.store.stock_count(pid2), 1)   # 模板没被吃掉，可继续卖
        # 关闭后恢复按份扣减
        self.app.dispatch(msg_update(self.ADMIN, f"/unlimited {pid2} off"))
        o2, err = self.store.create_order(self.BUYER, "u", pid2, 1, "manual", 30)
        self.assertIsNone(err)
        self.store.fulfill(o2["id"])
        self.assertEqual(self.store.stock_count(pid2), 0)

    def test_unlimited_sold_repeatedly_without_stock(self):
        pid2 = self.store.add_product("源码包", 9900, "")
        self.store.add_stock(pid2, "file", "FILE_ONE", "src.zip")
        self.store.set_product_unlimited(pid2, True)
        for i in range(3):
            order, err = self.store.create_order(100 + i, "u", pid2, 2, "manual", 30)
            self.assertIsNone(err, err)
            ok, items, why = self.store.fulfill(order["id"])
            self.assertTrue(ok, why)
            self.assertEqual(len(items), 2)
        self.assertEqual(self.store.stock_count(pid2), 1)
        # 不限量商品不该出现在低库存预警里
        s = self.store.stats()
        self.assertNotIn(pid2, [x["id"] for x in s["low_stock"]])

    def test_unlimited_without_template_cannot_order(self):
        pid2 = self.store.add_product("空商品", 100, "")
        self.store.set_product_unlimited(pid2, True)
        order, err = self.store.create_order(self.BUYER, "u", pid2, 1, "manual", 30)
        self.assertIsNone(order)
        self.assertIn("请先为该商品上传文件", err)

    def test_old_db_is_migrated(self):
        # 模拟旧库：手工建一张没有 unlimited 列的表，再交给 Store 迁移
        import sqlite3
        path = os.path.join(self.tmp, "old.db")
        c = sqlite3.connect(path)
        c.executescript(
            "CREATE TABLE products (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,"
            " price_cents INTEGER NOT NULL, description TEXT NOT NULL DEFAULT '',"
            " usdt_unit_micro INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1,"
            " created_at INTEGER NOT NULL);"
            "INSERT INTO products(name, price_cents, created_at) VALUES('老商品', 100, 0);"
        )
        c.commit()
        c.close()
        st = Store(path)
        cols = {r["name"] for r in st.conn().execute("PRAGMA table_info(products)")}
        self.assertIn("unlimited", cols)
        self.assertEqual(st.product(1)["unlimited"], 0)

    def test_my_orders_list(self):
        order = self.buy()
        self.app.dispatch(msg_update(self.BUYER, "/orders"))
        self.assertIn(order["no"], self.api.last(self.BUYER))

    # ---------------------------------------------------------------- 纯函数
    def test_money_and_sign(self):
        self.assertEqual(money_to_cents("29.90"), 2990)
        self.assertEqual(money_to_cents("0.01"), 1)
        self.assertEqual(money_to_cents("100"), 10000)
        form = {"pid": self.cfg.epay_pid, "money": "1.00", "out_trade_no": "X",
                "trade_status": "TRADE_SUCCESS"}
        sign = epay_sign(form, self.KEY)
        self.assertEqual(len(sign), 32)
        self.assertEqual(epay_sign({**form, "sign": "zzz"}, self.KEY), sign, "sign 字段不参与签名")
        ok, why = epay_verify(self.cfg, {**form, "sign": sign})
        self.assertTrue(ok, why)
        self.assertFalse(epay_verify(self.cfg, {**form, "sign": "0" * 32})[0])

    def test_usdt_unit_rounding(self):
        self.assertEqual(usdt_unit_micro(2990, 7.2), 4150000)   # 4.15
        self.assertEqual(usdt_unit_micro(1000, 7.0), 1430000)  # 1.4285 -> 1.43
        with self.assertRaises(ValueError):
            usdt_unit_micro(100, 0)

    # ---------------------------------------------------------------- 美化/图片/向导
    def test_product_card_uses_photo_when_set(self):
        self.store.set_product_photo(self.pid, "PHOTO_BIG")
        self.app.dispatch(cb_update(self.BUYER, f"p:{self.pid}"))
        kinds = [e["kind"] for e in self.api.events]
        self.assertIn("photo", kinds)
        photo_ev = [e for e in self.api.events if e["kind"] == "photo"][-1]
        self.assertEqual(photo_ev["photo"], "PHOTO_BIG")
        self.assertIn("源码A", photo_ev["text"])

    def test_product_card_plain_when_no_photo(self):
        self.app.dispatch(cb_update(self.BUYER, f"p:{self.pid}"))
        self.assertNotIn("photo", [e["kind"] for e in self.api.events])
        self.assertIn("源码A", self.api.last(self.BUYER))

    def test_card_switches_photo_in_place(self):
        self.store.set_product_photo(self.pid, "PHOTO_BIG")
        upd = cb_update(self.BUYER, f"p:{self.pid}")
        upd["callback_query"]["message"]["photo"] = [{"file_id": "PHOTO_BIG"}]
        self.app.dispatch(upd)
        self.assertIn("edit_media", [e["kind"] for e in self.api.events])

    def test_admin_panel_and_manage_view(self):
        self.app.dispatch(msg_update(self.ADMIN, "/admin"))
        text = self.api.last(self.ADMIN)
        self.assertIn("管理后台", text)
        kb_texts = [b["text"] for row in self.api.last_kb(self.ADMIN)["inline_keyboard"] for b in row]
        self.assertIn("新增商品", kb_texts)
        self.app.dispatch(cb_update(self.ADMIN, f"adm:mg:{self.pid}"))
        text = self.api.last(self.ADMIN)
        self.assertIn("价格", text)
        self.assertIn("卡密 3 条", text)

    def test_wizard_creates_product_with_photo(self):
        self.app.dispatch(cb_update(self.ADMIN, "adm:new"))
        self.assertIn("第 1 步", self.api.last(self.ADMIN))
        self.app.dispatch(msg_update(self.ADMIN, "新的源码包"))
        self.assertIn("第 2 步", self.api.last(self.ADMIN))
        self.app.dispatch(msg_update(self.ADMIN, "12.5"))
        self.assertIn("第 3 步", self.api.last(self.ADMIN))
        self.app.dispatch(msg_update(self.ADMIN, "v2.0\nPython\nLinux\n自动发货\n30天"))
        self.assertIn("第 4 步", self.api.last(self.ADMIN))
        self.app.dispatch(msg_update(self.ADMIN, "源码已加密"))
        self.assertIn("图片", self.api.last(self.ADMIN))
        self.app.dispatch(photo_update(self.ADMIN, "PHOTO_NEW"))
        created = [p for p in self.store.products(include_inactive=True) if p["name"] == "新的源码包"]
        self.assertEqual(len(created), 1)
        self.assertEqual(created[0]["price_cents"], 1250)
        self.assertEqual(created[0]["photo"], "PHOTO_NEW")
        attrs = self.store.product_attrs(created[0]["id"])
        self.assertEqual(attrs["版本"], "v2.0")
        self.assertEqual(attrs["运行环境"], "Linux")
        self.assertEqual(created[0]["description"], "源码已加密")
        self.assertIn("商品已创建", self.api.last(self.ADMIN))

    def test_admin_sets_premium_emoji(self):
        self.app.dispatch(cb_update(self.ADMIN, "adm:emopick:deliver"))
        self.assertIn("高级表情", self.api.events[-1]["text"])
        msg = msg_update(self.ADMIN, "✅")
        msg["message"]["entities"] = [{"type": "custom_emoji", "offset": 0, "length": 1,
                                       "custom_emoji_id": "5368324170671202286"}]
        self.app.dispatch(msg)
        self.assertEqual(self.store.get_setting("emoji"), '{"deliver": "5368324170671202286"}')
        self.assertEqual(self.app.store.get_setting("emoji").count("deliver"), 1)

    def test_premium_emoji_wraps_configured_slot(self):
        import json
        from app import ui
        self.store.set_setting("emoji", json.dumps({"deliver": "111222333"}))
        self.app.reload_emoji()
        self.assertEqual(ui.em("✅", "deliver"), '<tg-emoji emoji-id="111222333">✅</tg-emoji>')
        self.assertEqual(ui.em("✅", "shop"), "✅")

    def test_product_card_keeps_buy_button(self):
        self.app.dispatch(cb_update(self.BUYER, f"p:{self.pid}"))
        kb = self.api.last_kb(self.BUYER)
        datas = [b.get("callback_data") for row in kb["inline_keyboard"] for b in row]
        self.assertIn(f"buy:{self.pid}", datas)
        texts = [b.get("text", "") for row in kb["inline_keyboard"] for b in row]
        self.assertTrue(any("立即购买" in t for t in texts), texts)

    def test_buy_then_choose_payment(self):
        self.app.dispatch(cb_update(self.BUYER, f"buy:{self.pid}"))
        kb = self.api.last_kb(self.BUYER)
        datas = [b.get("callback_data") for row in kb["inline_keyboard"] for b in row]
        self.assertIn(f"pm:{self.pid}:1:alipay", datas)

    def test_bot_reacts_to_incoming_message(self):
        self.app.dispatch(msg_update(self.BUYER, "/start"))
        self.assertIn("👍", [r["emoji"] for r in self.api.reactions])

    def test_bot_reacts_to_its_own_message(self):
        self.app.dispatch(msg_update(self.BUYER, "/start"))
        send_id = [e for e in self.api.events if e["kind"] == "send"][-1]
        ids = [r["message_id"] for r in self.api.reactions if r["emoji"] == "👍"]
        self.assertTrue(any(i and i > 0 for i in ids), ids)

    def test_delivery_reacts_with_party(self):
        order, err = self.store.create_order(
            self.BUYER, "tester", self.pid, 1, "manual", 30)
        self.assertIsNone(err)
        self.store.mark_paid(order["no"], "MANUAL", 2990)
        self.app.deliver_order(self.store.order(order["no"]))
        self.assertIn("🎉", [r["emoji"] for r in self.api.reactions])

    def _delivered_order(self):
        order, err = self.store.create_order(
            self.BUYER, "tester", self.pid, 1, "manual", 30)
        self.assertIsNone(err)
        self.store.mark_paid(order["no"], "MANUAL", 2990)
        self.app.deliver_order(self.store.order(order["no"]))
        return order["no"]

    def test_my_orders_has_resend_button_and_resends(self):
        no = self._delivered_order()
        before = len(self.api.events)
        self.app.dispatch(msg_update(self.BUYER, "/orders"))
        labels = [b["text"] for row in self.api.last_kb(self.BUYER)["inline_keyboard"] for b in row]
        self.assertIn(f"重新发送 {no}", labels)
        self.app.dispatch(cb_update(self.BUYER, f"od:{no}"))
        after = [e for e in self.api.events[before:] if e["kind"] in ("send", "photo", "doc")]
        self.assertGreaterEqual(len(after), 2)

    def test_buyer_cannot_resend_someone_elses_order(self):
        no = self._delivered_order()
        self.app.dispatch(cb_update(self.BUYER + 1, f"od:{no}"))
        self.assertIn("不是你的订单", self.api.toasts[-1])

    def test_admin_deletes_order_after_confirm(self):
        no = self._delivered_order()
        self.app.dispatch(cb_update(self.ADMIN, f"adm:o:{no}"))
        labels = [b["text"] for row in self.api.last_kb(self.ADMIN)["inline_keyboard"] for b in row]
        self.assertIn("删除订单", labels)
        self.app.dispatch(cb_update(self.ADMIN, f"adm:delorder:{no}"))
        self.app.dispatch(cb_update(self.ADMIN, f"adm:delyesorder:{no}"))
        self.assertIsNone(self.store.order(no))

    def test_old_orders_are_purged(self):
        no = self._delivered_order()
        order = self.store.order(no)
        self.store.conn().execute(
            "UPDATE orders SET created_at=created_at-8*86400 WHERE id=?", (order["id"],))
        self.store.conn().commit()
        self.assertEqual(self.store.purge_orders(7), 1)
        self.assertIsNone(self.store.order(no))

    def test_qr_message_gets_hourglass_reaction(self):
        self.mapi_result = ({"payurl": "https://pay.test/pay/submit/HG/", "trade_no": "T9"}, "ok")
        self.buy(method="alipay")
        self.assertIn("⏳", [r["emoji"] for r in self.api.reactions])

    def test_album_sent_for_multiple_media(self):
        self.store.add_media(self.pid, "photo", "PIC1")
        self.store.add_media(self.pid, "video", "VID1")
        self.app.dispatch(cb_update(self.BUYER, f"p:{self.pid}"))
        album = [e for e in self.api.events if e["kind"] == "album"]
        self.assertEqual(len(album), 1)
        self.assertEqual([i["kind"] for i in album[0]["items"]], ["photo", "video"])
        # 相册后面紧跟带按钮的卡片
        last = self.api.events[-1]
        self.assertEqual(last["kind"], "send")
        datas = [b.get("callback_data") for row in last["kb"]["inline_keyboard"] for b in row]
        self.assertIn(f"buy:{self.pid}", datas)

    def test_single_video_card_has_buttons(self):
        self.store.add_media(self.pid, "video", "ONLYVID")
        self.app.dispatch(cb_update(self.BUYER, f"p:{self.pid}"))
        ev = [e for e in self.api.events if e["kind"] == "video"]
        self.assertEqual(len(ev), 1)
        datas = [b.get("callback_data") for row in ev[0]["kb"]["inline_keyboard"] for b in row]
        self.assertIn(f"buy:{self.pid}", datas)

    def test_admin_adds_media_by_sending_photos(self):
        self.app.dispatch(cb_update(self.ADMIN, f"adm:media:{self.pid}"))
        self.app.dispatch(photo_update(self.ADMIN, "BIG1"))
        self.app.dispatch(doc_update(self.ADMIN, "DOCX", "x.zip"))
        items = self.store.media_list(self.pid)
        self.assertEqual([i["file_id"] for i in items], ["BIG1"])

    def test_buy_sends_qr_code_image(self):
        self.mapi_result = ({"payurl": "https://pay.test/pay/submit/XYZ/", "trade_no": "T1"}, "ok")
        self.buy(method="alipay")
        ev = [e for e in self.api.events if e["kind"] == "qr"]
        self.assertEqual(len(ev), 1)
        self.assertIn("扫码支付", ev[0]["text"])
        self.assertGreater(ev[0]["png_len"], 100)
        urls = [b.get("url") for row in ev[0]["kb"]["inline_keyboard"] for b in row]
        self.assertIn("https://pay.test/pay/submit/XYZ/", urls)
        datas = [b.get("callback_data") for row in ev[0]["kb"]["inline_keyboard"] for b in row]
        self.assertTrue(any(d and d.startswith("cancel:SP") for d in datas), datas)

    def test_buy_falls_back_to_link_when_mapi_down(self):
        self.mapi_result = (None, "boom")
        self.buy(method="alipay")
        self.assertFalse([e for e in self.api.events if e["kind"] == "qr"])
        kb = self.api.last_kb(self.BUYER)
        urls = [b.get("url", "") for row in kb["inline_keyboard"] for b in row]
        self.assertTrue(any("submit.php" in u for u in urls), urls)

    def test_no_test_order_button_anywhere(self):
        # 买家侧：没有免付款按钮，旧键盘的 pmt 回调也无效
        self.app.dispatch(cb_update(self.BUYER, f"p:{self.pid}"))
        labels = " ".join(b["text"] for row in self.api.last_kb(self.BUYER)["inline_keyboard"]
                          for b in row)
        self.assertNotIn("测试下单", labels)
        self.assertNotIn("pmt:", labels)
        self.app.dispatch(cb_update(self.BUYER, f"pmt:{self.pid}:1"))
        self.assertEqual(self.store.user_orders(self.BUYER), [])
        # 管理员侧也没有了
        self.app.dispatch(cb_update(self.ADMIN, f"p:{self.pid}"))
        admin_labels = " ".join(b["callback_data"]
                                for row in self.api.last_kb(self.ADMIN)["inline_keyboard"]
                                for b in row)
        self.assertNotIn("pmt:", admin_labels)

    def test_homepage_lists_product_names_in_one_line(self):
        self.app.dispatch(msg_update(self.BUYER, "/start"))
        text = self.api.last(self.BUYER)
        self.assertIn("编号1-源码A-点击看UI", text)
        self.assertIn("<a href=\"https://t.me/test_bot\">", text)

    def test_repeat_start_is_cooled_down(self):
        self.app.dispatch(msg_update(self.BUYER, "/start"))
        first = len(self.api.sends)
        self.app.dispatch(msg_update(self.BUYER, "/start"))
        self.assertEqual(len(self.api.sends), first, "冷却期内不该再发首页")

    def test_admin_start_not_cooled_down(self):
        self.app.dispatch(msg_update(self.ADMIN, "/start"))
        first = len(self.api.sends)
        self.app.dispatch(msg_update(self.ADMIN, "/start"))
        self.assertGreater(len(self.api.sends), first)

    def test_reaction_budget_limits_flood(self):
        self.app._react_tokens = 0.0
        self.app._react_ts = __import__("time").time()
        self.assertFalse(self.app._react_allowed())

    def test_new_user_cap_blocks_extra_newcomers(self):
        self.app.cfg.flood_new_per_minute = 1
        self.app.dispatch(msg_update(91001, "/start"))
        self.assertTrue(any(e.get("chat") == 91001 for e in self.api.events), "第一个新用户应正常回复")
        before = len(self.api.events)
        self.app.dispatch(msg_update(91002, "/start"))
        self.assertEqual(len(self.api.events), before, "超出配额的新用户应被静默丢弃")
        self.assertFalse(self.store.has_user(91002))

    def test_blocked_user_is_recorded_not_stored(self):
        self.app.cfg.flood_new_per_minute = 1
        self.app.dispatch(msg_update(92002, "/start"))
        self.app.dispatch(msg_update(92003, "/start"))
        self.assertTrue(self.store.has_user(92002))
        self.assertFalse(self.store.has_user(92003))
        rows, total = self.store.blocked_page(0, 8)
        self.assertGreaterEqual(total, 1)

    def test_429_waits_and_retries_same_call(self):
        """被 Telegram 限流时按 retry_after 等待后重试同一条请求，不丢消息。"""
        from app.tg import TgApi, TgError
        api = TgApi("dummy")
        calls = {"n": 0}

        def fake_post(method, params):
            calls["n"] += 1
            if calls["n"] == 1:
                raise TgError(method, "Too Many Requests: retry after 1", 429, retry_after=1)
            return {"message_id": 7}

        api._post = fake_post
        self.assertEqual(api.call("sendMessage", chat_id=1, text="hi"), {"message_id": 7})
        self.assertEqual(calls["n"], 2)
        # 冷却期间后续请求也会排队（这里只验证冷却时间已设置）
        self.assertGreater(api._cooldown_until, 0)

    def test_any_client_language_sees_chinese(self):
        """英文/俄文客户端也一律中文（英文界面已按用户要求下线）。"""
        self.cfg.verify_new_users = False
        for uid, lang in ((97001, "en"), (97003, "ru"), (97002, "zh-hans")):
            upd = msg_update(uid, "/start")
            upd["message"]["from"]["language_code"] = lang
            self.app.dispatch(upd)
            home = [m for m in self.api.sends if m["kind"] == "send"][-1]
            self.assertIn("在售商品", home["text"])
            self.assertNotIn("Items in stock", home["text"])

    def test_unverified_user_is_not_counted(self):
        self.cfg.verify_new_users = True
        before = self.store.active_users(30)
        self.app.dispatch(msg_update(96010, "/start"))
        self.assertFalse(self.store.has_user(96010), "没过验证不应写进用户表")
        self.assertEqual(self.store.active_users(30), before)
        st = self.app.store.get_challenge(96010)
        self.app.dispatch(cb_update(96010, f"vf:{st['token']}:{st['answer']}"))
        self.assertTrue(self.store.has_user(96010))
        self.assertEqual(self.store.active_users(30), before + 1)

    def test_first_start_requires_human_check(self):
        self.cfg.verify_new_users = True
        upd = msg_update(96001, "/start")
        self.app.dispatch(upd)
        self.assertIn("人机验证", self.api.last(96001, "send"))
        self.assertFalse(self.store.is_verified(96001))
        # 验证前点什么都没用
        self.app.dispatch(cb_update(96001, "cat"))
        self.assertEqual([m for m in self.api.sends if m["kind"] == "photo"], [])

    def test_answer_check_then_enters_shop(self):
        self.cfg.verify_new_users = True
        self.app.dispatch(msg_update(96002, "/start"))
        st = self.app.store.get_challenge(96002)
        self.app.dispatch(cb_update(96002, f"vf:{st['token']}:{st['answer']}"))
        self.assertTrue(self.store.is_verified(96002))
        texts = [m["text"] for m in self.api.sends if m["kind"] == "send"]
        self.assertTrue(any("测试小店" in t for t in texts), "验证通过后应进入商店")

    def test_wrong_answer_asks_again(self):
        self.cfg.verify_new_users = True
        self.app.dispatch(msg_update(96003, "/start"))
        st = self.app.store.get_challenge(96003)
        wrong = next(v for v in (st["answer"] + 1, st["answer"] - 1))
        self.app.dispatch(cb_update(96003, f"vf:{st['token']}:{wrong}"))
        self.assertFalse(self.store.is_verified(96003))
        self.assertNotEqual(self.app.store.get_challenge(96003)["token"], st["token"])
        self.assertTrue(any("回答错误" in m["text"] for m in self.api.sends
                            if m["kind"] == "send" and isinstance(m.get("text"), str)))

    def test_captcha_survives_restart(self):
        """机器人重启后，用户手里的旧验证按钮仍然有效（状态存数据库）。"""
        self.cfg.verify_new_users = True
        self.app.dispatch(msg_update(96030, "/start"))
        st = self.app.store.get_challenge(96030)
        restarted = App(self.cfg, self.app.store, FakeApi())   # 模拟重启：内存全丢
        restarted.dispatch(cb_update(96030, f"vf:{st['token']}:{st['answer']}"))
        self.assertTrue(self.store.is_verified(96030))
        self.assertIsNone(self.store.get_challenge(96030), "验证通过后应清掉题目")

    def test_anon_users_can_be_blocked(self):
        self.app.cfg.block_anon_users = True
        self.app.cfg.flood_new_per_minute = 0
        anon = msg_update(95001, "/start")
        anon["message"]["from"]["username"] = ""
        self.app.dispatch(anon)
        self.assertFalse(self.store.has_user(95001), "无用户名的号应被拦下")
        self.assertGreaterEqual(self.store.blocked_total(), 1)
        # 有用户名的新号正常放行
        upd = msg_update(95002, "/start")
        upd["message"]["from"]["username"] = "realbuyer"
        self.app.dispatch(upd)
        self.assertTrue(self.store.has_user(95002))

    def test_admin_visitors_page(self):
        self.store.add_blocked(93001, "", "Zombie One")
        self.app.dispatch(cb_update(self.ADMIN, "adm:visitors"))
        text = self.api.last(self.ADMIN)
        self.assertIn("访客过滤", text)
        self.assertIn("拦截", text)

    def test_delete_users_keeps_buyers(self):
        self.store.touch_user(94001, "", "zombie")
        self.store.touch_user(94002, "", "buyer")
        self.store.touch_user(self.BUYER, "buyer", "buyer")
        o, err = self.store.create_order(self.BUYER, "buyer", self.pid, 1, "manual", 30)
        self.assertIsNone(err)
        n = self.store.delete_users([94001, self.BUYER])
        self.assertEqual(n, 1)
        self.assertFalse(self.store.has_user(94001))
        self.assertTrue(self.store.has_user(self.BUYER))

    def test_footer_on_homepage_and_product_card(self):
        self.app.dispatch(msg_update(self.BUYER, "/start"))
        self.assertEqual(self.api.last(self.BUYER).count("✦ 测试小店 ✦ @test_bot"), 3)
        self.app.dispatch(cb_update(self.BUYER, f"p:{self.pid}"))
        self.assertEqual(self.api.last(self.BUYER).count("✦ 测试小店 ✦ @test_bot"), 3)

    def test_admin_users_list_shows_user(self):
        self.app.dispatch(msg_update(self.BUYER, "/start"))
        self.app.dispatch(cb_update(self.ADMIN, "adm:users"))
        text = self.api.last(self.ADMIN)
        self.assertIn(str(self.BUYER), text)
        labels = [b["text"] for row in self.api.last_kb(self.ADMIN)["inline_keyboard"] for b in row]
        self.assertIn("1/1", labels)

    def test_product_admin_page_has_attrs_button(self):
        self.app.dispatch(cb_update(self.ADMIN, f"adm:mg:{self.pid}"))
        labels = [b["text"] for row in self.api.last_kb(self.ADMIN)["inline_keyboard"] for b in row]
        self.assertIn("改资料", labels)
        self.app.dispatch(cb_update(self.ADMIN, f"adm:attrs:{self.pid}"))
        self.assertIn("edit_attrs", [f["kind"] for f in self.app.flow.values()])

    def test_button_label_uses_product_name_not_game_field(self):
        self.store.set_product_attrs(self.pid, {"版本": "v1.0"})
        self.app.dispatch(msg_update(self.BUYER, "/start"))
        labels = [b["text"] for row in self.api.last_kb(self.BUYER)["inline_keyboard"] for b in row]
        self.assertTrue(any("源码A" in t for t in labels), labels)
        self.assertFalse(any("v1.0" in t for t in labels), labels)

    def test_kb_flattens_nested_list_rows(self):
        from app.tg import kb
        mark = kb([[("a", "x"), [("b", "y")]]])["inline_keyboard"]
        for row in mark:
            for btn in row:
                self.assertIsInstance(btn, dict)
                self.assertIn("text", btn)

    def test_product_admin_page_with_media_has_valid_keyboard(self):
        pid = self.store.add_product("示例商品", 3000, "", 0)
        self.store.add_stock(pid, "file", "FILEID", "src.zip")
        self.store.add_media(pid, "photo", "PHOTO1")
        self.app.dispatch(cb_update(self.ADMIN, f"adm:mg:{pid}"))
        mark = self.api.last_kb()["inline_keyboard"]
        for row in mark:
            for btn in row:
                self.assertIsInstance(btn, dict)
        labels = [b["text"] for row in mark for b in row]
        self.assertIn("清空媒体", labels)
        self.assertIn("加图片/视频", labels)

    def test_admin_sets_price(self):
        self.app.dispatch(cb_update(self.ADMIN, f"adm:price:{self.pid}"))
        self.assertIn("当前", self.api.last(self.ADMIN))
        self.app.dispatch(msg_update(self.ADMIN, "88.5"))
        self.assertEqual(self.store.product(self.pid)["price_cents"], 8850)
        self.assertIn("￥88.50", self.api.last(self.ADMIN))
        # 非法价格不落库
        self.app.dispatch(cb_update(self.ADMIN, f"adm:price:{self.pid}"))
        self.app.dispatch(msg_update(self.ADMIN, "abc"))
        self.assertEqual(self.store.product(self.pid)["price_cents"], 8850)

    def test_admin_broadcasts_product_page(self):
        """群发商品：两个用户都会收到带商品名的卡片，按钮能直接下单。"""
        for uid in (98101, 98102):
            self.store.touch_user(uid, f"u{uid}", "买家")
            self.store.set_user_verified(uid)
        self.app.dispatch(cb_update(self.ADMIN, "adm:pcast"))
        self.assertIn("群发商品", self.api.last(self.ADMIN))
        self.app.dispatch(cb_update(self.ADMIN, f"adm:pcast:{self.pid}"))
        self.assertIn("确认群发", str(self.api.last_kb()))
        self.app.dispatch(cb_update(self.ADMIN, f"adm:pcastgo:{self.pid}"))
        for uid in (98101, 98102):
            texts = [m["text"] for m in self.api.sends if m["chat"] == uid]
            self.assertTrue(any("源码A" in t and "上新通知" in t for t in texts), texts)
        self.assertIn("群发完成", self.api.last(self.ADMIN))

    def test_admin_broadcast_carries_product_video(self):
        """群发要带上商品的视频/图片，不只是文字。"""
        self.store.add_media(self.pid, "video", "VIDEO_FILE_ID")
        self.store.touch_user(98201, "vid", "买家")
        self.store.set_user_verified(98201)
        self.app.dispatch(cb_update(self.ADMIN, f"adm:pcast:{self.pid}"))
        self.assertIn("视频 1", self.api.last(self.ADMIN))
        self.app.dispatch(cb_update(self.ADMIN, f"adm:pcastgo:{self.pid}"))
        vids = [m for m in self.api.events if m["kind"] == "video" and m["chat"] == 98201]
        self.assertEqual(len(vids), 1, self.api.events[-5:])
        self.assertIn("上新通知", vids[0]["text"])
        self.assertIn("VIDEO_FILE_ID", str(vids[0].get("file")))

    def test_admin_broadcast_album_when_many_media(self):
        self.store.add_media(self.pid, "photo", "P1")
        self.store.add_media(self.pid, "video", "V1")
        self.store.touch_user(98301, "album", "买家")
        self.store.set_user_verified(98301)
        self.app.dispatch(cb_update(self.ADMIN, f"adm:pcastgo:{self.pid}"))
        albums = [m for m in self.api.events if m["kind"] == "album" and m["chat"] == 98301]
        self.assertEqual(len(albums), 1, self.api.events[-6:])
        texts = [m["text"] for m in self.api.sends if m["chat"] == 98301]
        self.assertTrue(any("上新通知" in t for t in texts), texts)

    def test_admin_replaces_source_package(self):
        """更换源码包：旧的可售文件下架，新的顶上去，已售历史保留。"""
        old = self.store.add_stock(self.pid, "file", "OLD_FILE_ID", "old.zip")
        self.store.set_product_unlimited(self.pid, False)
        self.app.dispatch(cb_update(self.ADMIN, f"adm:repl:{self.pid}"))
        self.assertIn("更换", self.api.last(self.ADMIN))
        self.app.dispatch(doc_update(self.ADMIN, "NEW_FILE_ID", "v2.zip"))
        items = self.store.available_stock(self.pid, 10)
        self.assertEqual([i["content"] for i in items], ["NEW_FILE_ID"])
        self.assertEqual(items[0]["file_name"], "v2.zip")
        self.assertEqual(self.store.stock_count(self.pid), 1)
        self.assertEqual(self.store.product(self.pid)["unlimited"], 1, "换完应保持不限量")
        self.assertNotIn(old, [i["id"] for i in items])
        self.assertIn("已换成新的", self.api.last(self.ADMIN))

    def test_admin_extracts_source_package(self):
        """提取源码包：管理员能收到当前发货用的文件。"""
        self.store.add_stock(self.pid, "file", "SRC_FILE_ID", "src.zip")
        self.app.dispatch(cb_update(self.ADMIN, f"adm:dump:{self.pid}"))
        self.assertIn("SRC_FILE_ID", [d["file"] for d in self.api.docs])
        self.assertIn("已提取", self.api.last(self.ADMIN))

    def test_admin_renames_and_redescribes_product(self):
        self.app.dispatch(cb_update(self.ADMIN, f"adm:name:{self.pid}"))
        self.app.dispatch(msg_update(self.ADMIN, "新名字源码"))
        self.assertEqual(self.store.product(self.pid)["name"], "新名字源码")
        self.app.dispatch(cb_update(self.ADMIN, f"adm:desc:{self.pid}"))
        self.app.dispatch(msg_update(self.ADMIN, "新的简介"))
        self.assertEqual(self.store.product(self.pid)["description"], "新的简介")
        self.app.dispatch(cb_update(self.ADMIN, f"adm:desc:{self.pid}"))
        self.app.dispatch(msg_update(self.ADMIN, "/skip"))
        self.assertEqual(self.store.product(self.pid)["description"], "")

    def test_buyer_cannot_replace_stock(self):
        self.app.dispatch(cb_update(97001, f"adm:repl:{self.pid}"))
        self.assertIn("无权限", self.api.toasts[-1])

    def test_admin_sets_all_products_unlimited(self):
        self.assertEqual(self.store.product(self.pid)["unlimited"], 0)
        pid2 = self.store.add_product("别的商品", 1000, "")
        self.app.dispatch(cb_update(self.ADMIN, "adm:unlall"))
        self.assertEqual(self.store.product(self.pid)["unlimited"], 1)
        self.assertEqual(self.store.product(pid2)["unlimited"], 1)
        self.assertIn("已把 2 个商品设为不限量", self.api.last(self.ADMIN))

    def test_admin_deletes_product_after_confirm(self):
        self.app.dispatch(cb_update(self.ADMIN, f"adm:del:{self.pid}"))
        self.assertIn("确定删除吗", self.api.events[-1]["text"])
        self.assertIsNotNone(self.store.product(self.pid))
        self.app.dispatch(cb_update(self.ADMIN, f"adm:delyes:{self.pid}"))
        self.assertIsNone(self.store.product(self.pid))
        self.assertIn("已删除商品", self.api.events[-1]["text"])

    def test_buyer_cannot_delete_product(self):
        self.app.dispatch(cb_update(self.BUYER, f"adm:delyes:{self.pid}"))
        self.assertIsNotNone(self.store.product(self.pid))

    def test_mau_tracks_active_users(self):
        self.app.dispatch(msg_update(1001, "/start"))
        self.app.dispatch(msg_update(1002, "/start"))
        self.assertEqual(self.store.active_users(30), 2)
        self.assertEqual(self.store.active_users(0) >= 0, True)
        self.assertEqual(self.store.stats()["mau"], 2)
        self.assertEqual(self.store.stats()["dau"], 2)

    def test_homepage_shows_mau_when_enough(self):
        for uid in range(2000, 2012):
            self.store.touch_user(uid)
        self.app.dispatch(msg_update(9, "/start"))
        self.assertIn("人光顾", self.api.events[-1]["text"])

    def test_homepage_hides_mau_when_too_few(self):
        self.store.touch_user(2001)
        self.app.dispatch(msg_update(9, "/start"))
        self.assertNotIn("人光顾", self.api.events[-1]["text"])

    def test_homepage_uses_banner_photo(self):
        self.store.set_setting("banner", "BANNER_FILE_ID")
        self.app.dispatch(msg_update(9, "/start"))
        ev = self.api.events[-1]
        self.assertEqual(ev["kind"], "photo")
        self.assertEqual(ev["photo"], "BANNER_FILE_ID")
        self.assertIn("测试小店", ev["text"])

    def test_homepage_without_banner_is_text(self):
        self.app.dispatch(msg_update(9, "/start"))
        self.assertEqual(self.api.events[-1]["kind"], "send")

    def test_buy_goes_straight_to_payment(self):
        self.app.dispatch(cb_update(self.BUYER, f"buy:{self.pid}"))
        text = self.api.last(self.BUYER)
        self.assertIn("确认订单", text)
        self.assertIn("￥29.90", text)
        buttons = [b for row in self.api.last_kb(self.BUYER)["inline_keyboard"] for b in row]
        self.assertTrue(any(b.get("callback_data") == f"pm:{self.pid}:1:alipay" for b in buttons))

    def test_admin_sets_intro_and_attrs(self):
        self.app.dispatch(cb_update(self.ADMIN, "adm:intro"))
        self.app.dispatch(msg_update(self.ADMIN, "<b>自定义首页</b>\n只有介绍"))
        self.assertEqual(self.store.get_setting("intro"), "<b>自定义首页</b>\n只有介绍")
        self.app.dispatch(msg_update(self.BUYER, "/start"))
        self.assertIn("自定义首页", self.api.last(self.BUYER))

        self.app.dispatch(cb_update(self.ADMIN, f"adm:attrs:{self.pid}"))
        self.app.dispatch(msg_update(self.ADMIN, "版本：v1.0\n语言：Python\n运行环境：Linux"))
        attrs = self.store.product_attrs(self.pid)
        self.assertEqual(attrs["版本"], "v1.0")
        self.assertEqual(attrs["语言"], "Python")
        self.app.dispatch(cb_update(self.BUYER, f"p:{self.pid}"))
        card = self.api.last(self.BUYER)
        self.assertIn("v1.0", card)
        self.assertIn("<b>版本：", card)
        self.assertIn("运行环境", card)

    def test_wizard_cancel(self):
        self.app.dispatch(cb_update(self.ADMIN, "adm:new"))
        self.app.dispatch(msg_update(self.ADMIN, "/cancel"))
        self.assertIn("已取消", self.api.last(self.ADMIN))
        self.assertFalse(self.app.flow.get(self.ADMIN))
        # 取消后普通消息回到商店目录，不再被向导吃掉
        self.app.dispatch(msg_update(self.ADMIN, "随便一句"))
        self.assertIn("测试小店", self.api.last(self.ADMIN))

    def test_wizard_rejects_bad_price(self):
        self.app.dispatch(cb_update(self.ADMIN, "adm:new"))
        self.app.dispatch(msg_update(self.ADMIN, "商品X"))
        self.app.dispatch(msg_update(self.ADMIN, "abc"))
        self.assertIn("价格要写成数字", self.api.last(self.ADMIN))
        self.assertTrue(self.app.flow.get(self.ADMIN))

    def test_upload_photo_sets_product_photo(self):
        self.app.dispatch(cb_update(self.ADMIN, f"adm:photo:{self.pid}"))
        self.app.dispatch(photo_update(self.ADMIN, "PHOTO_SET"))
        self.assertEqual(self.store.product(self.pid)["photo"], "PHOTO_SET")
        self.assertIn("封面已更新", self.api.last(self.ADMIN))

    def test_flow_file_upload_attaches_stock(self):
        self.app.dispatch(cb_update(self.ADMIN, f"adm:file:{self.pid}"))
        self.app.dispatch(doc_update(self.ADMIN, "DOCX", "src.zip"))
        self.assertEqual(self.store.stock_count(self.pid), 4)
        self.assertTrue(self.store.product(self.pid)["unlimited"])
        self.assertIn("不限量", self.api.last(self.ADMIN))

    def test_flow_stock_text_bulk(self):
        self.app.dispatch(cb_update(self.ADMIN, f"adm:stock:{self.pid}"))
        self.app.dispatch(msg_update(self.ADMIN, "N1\nN2"))
        self.assertEqual(self.store.stock_count(self.pid), 5)
        self.assertIn("补充", self.api.last(self.ADMIN))

    def test_non_admin_cannot_enter_wizard(self):
        self.app.dispatch(cb_update(self.BUYER, "adm:new"))
        self.assertFalse(self.app.flow.get(self.BUYER))
        self.assertIn("无权限", self.api.toasts[-1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
