# telegram BOT开发认准 @sad1881
"""核心：更新分发、购买流程、支付到账、自动发货、过期回收、链上监听。"""
from __future__ import annotations

import logging
import random
import secrets
import threading
import time

from . import pay, qr, ui
from .admin import AdminMixin
from .db import Store
from .tg import TgApi, TgError, kb

log = logging.getLogger("shop.shop")


class App(AdminMixin):
    def __init__(self, cfg, store: Store, api):
        self.cfg = cfg
        self.store = store
        self.api = api
        self._stop = threading.Event()
        # 验证题状态存在数据库（表 pending_verify），重启后旧按钮仍可用
        self._last_start: dict[int, float] = {}
        self._new_user_ts: list[float] = []
        self._react_tokens = max(1.0, float(getattr(cfg, "react_per_second", 8.0)))
        self._react_ts = time.time()
        self._reload_emoji()
        # 管理员交互向导的临时状态：uid -> {"kind":..., "step":..., "data":{...}}
        self.flow: dict[int, dict] = {}

    def _reload_emoji(self):
        import json as _json
        raw = self.store.get_setting("emoji", "{}")
        try:
            ui.set_emoji_map(_json.loads(raw or "{}"))
        except Exception:
            ui.set_emoji_map({})

    def reload_emoji(self):
        self._reload_emoji()

    # ================================================================ 基础设施
    def is_admin(self, uid) -> bool:
        return int(uid or 0) in set(self.cfg.admin_ids)

    # ---------------------------------------------------------------- 语言
    def send(self, chat_id, text, keyboard=None):
        try:
            sent = self.api.send_message(chat_id, text, keyboard=keyboard)
            if isinstance(sent, dict):
                # 机器人自己发的消息也贴一个表情
                self._react(chat_id, sent.get("message_id"), ui.REACT_OUTGOING)
            return sent
        except TgError as exc:
            log.warning("send failed chat=%s: %s", chat_id, exc)
            return None

    def _accept_new_user(self) -> bool:
        """每分钟新用户配额；0 表示不限制。被刷量时用它保住服务能力。"""
        cap = int(getattr(self.cfg, "flood_new_per_minute", 0) or 0)
        if cap <= 0:
            return True
        now_ts = time.time()
        self._new_user_ts = [t for t in self._new_user_ts if now_ts - t < 60]
        if len(self._new_user_ts) >= cap:
            return False
        self._new_user_ts.append(now_ts)
        return True

    def _react_allowed(self) -> bool:
        """令牌桶：被刷时优先保住正常消息，表情是锦上添花，可以丢。"""
        rate = max(1.0, float(getattr(self.cfg, "react_per_second", 8.0)))
        now_ts = time.time()
        self._react_tokens = min(rate * 3, self._react_tokens + (now_ts - self._react_ts) * rate)
        self._react_ts = now_ts
        if self._react_tokens < 1.0:
            return False
        self._react_tokens -= 1.0
        return True

    # ---------------------------------------------------------------- 人机验证
    def _send_challenge(self, chat_id, uid, wrong: bool = False):
        answer = random.randint(10, 99)
        pool = {answer}
        while len(pool) < 4:
            other = random.randint(10, 99)
            if all(abs(other - v) > 1 for v in pool):
                pool.add(other)
        options = sorted(pool)
        random.shuffle(options)
        token = secrets.token_hex(4)
        self.store.put_challenge(uid, answer, token)
        log.info("人机验证下发 uid=%s answer=%s", uid, answer)
        prefix = "回答错误，再试一次。\n\n" if wrong else ""
        self.send(chat_id, prefix + ui.verify_text(answer), ui.verify_kb(options, token))

    def _cb_verify(self, cb, data: str) -> bool:
        parts = data.split(":")
        chat_id = ((cb.get("message") or {}).get("chat") or {}).get("id")
        uid = (cb.get("from") or {}).get("id")
        if len(parts) != 3 or not uid:
            return False
        st = self.store.get_challenge(uid)
        if not st or st["token"] != parts[1] or time.time() - st["created_at"] > 600:
            log.info("人机验证状态失效 uid=%s 有记录=%s", uid, bool(st))
            self._send_challenge(chat_id or uid, uid)
            return True
        if str(st["answer"]) != parts[2]:
            log.info("人机验证答错 uid=%s 答=%s 正确=%s", uid, parts[2], st["answer"])
            self._send_challenge(chat_id or uid, uid, wrong=True)
            return True
        self.store.drop_challenge(uid)
        log.info("人机验证通过 uid=%s", uid)
        frm = cb.get("from") or {}
        self.store.touch_user(uid, frm.get("username") or "", frm.get("first_name") or "")
        self.store.set_user_verified(uid)
        self.show_catalog(chat_id or uid, uid)
        return True

    def _react(self, chat_id, message_id, emoji: str):
        """给消息打表情回应；接口对权限敏感，失败了也不能影响发货。"""
        if not chat_id or not message_id:
            return
        if not self._react_allowed():
            return
        try:
            self.api.set_message_reaction(chat_id, message_id, emoji)
        except TgError as exc:
            log.debug("打表情失败 %s: %s", emoji, exc)

    def _render(self, cb, text, keyboard=None):
        """优先原地编辑，失败则发新消息。"""
        msg = cb.get("message") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        message_id = msg.get("message_id")
        if chat_id and message_id and msg.get("photo"):
            # 当前是图片消息：文本无法原地编辑，删掉重发，避免刷屏
            try:
                self.api.delete_message(chat_id, message_id)
            except TgError:
                pass
            self.send(chat_id, text, keyboard)
            return
        if chat_id and message_id:
            try:
                self.api.edit_message_text(chat_id, message_id, text, keyboard=keyboard)
                return
            except TgError as exc:
                if "not modified" in str(exc).lower():
                    return
                log.debug("edit failed, fallback: %s", exc)
        if chat_id:
            self.send(chat_id, text, keyboard)

    def _render_media(self, cb, photo, caption, keyboard=None):
        """带图的卡片：原地换媒体，原消息不是媒体则删了重发。"""
        msg = cb.get("message") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        message_id = msg.get("message_id")
        if not photo:
            return self._render(cb, caption, keyboard)
        media = {"type": "photo", "media": photo, "caption": caption, "parse_mode": "HTML"}
        if chat_id and message_id and msg.get("photo") and msg["photo"]:
            try:
                self.api.edit_message_media(chat_id, message_id, media, keyboard=keyboard)
                return
            except TgError as exc:
                log.debug("edit media failed: %s", exc)
        if chat_id and message_id:
            try:
                self.api.delete_message(chat_id, message_id)
            except TgError:
                pass
        if chat_id:
            try:
                self.api.send_photo(chat_id, photo, caption, keyboard=keyboard)
            except TgError as exc:
                log.warning("send photo failed: %s", exc)
                self.send(chat_id, caption, keyboard)

    # ================================================================ 主循环
    def stop(self):
        self._stop.set()

    def run_forever(self):
        offset = None
        self._start_background()
        log.info("bot 已启动，开始轮询")
        while not self._stop.is_set():
            try:
                updates = self.api.get_updates(offset=offset, timeout=self.cfg.poll_timeout)
            except TgError as exc:
                log.warning("getUpdates 失败: %s", exc)
                time.sleep(3)
                continue
            for upd in updates:
                offset = int(upd["update_id"]) + 1
                try:
                    self.dispatch(upd)
                except Exception:  # 单条更新失败不能拖垮机器人
                    log.exception("处理更新失败: %s", upd.get("update_id"))
            if updates:
                try:
                    self.store.expire_due()
                except Exception:
                    log.exception("过期回收失败")

    def _start_background(self):
        threading.Thread(target=self._expire_loop, name="expire", daemon=True).start()
        if self.cfg.usdt_enabled:
            threading.Thread(target=self._usdt_loop, name="usdt", daemon=True).start()

    def _expire_loop(self):
        last_purge = 0.0
        while not self._stop.wait(30):
            try:
                for no in self.store.expire_due():
                    log.info("订单过期: %s", no)
                if time.time() - last_purge > 600:
                    last_purge = time.time()
                    self.store.purge_blocked(7)
                    n = self.store.purge_orders(self.cfg.order_keep_days)
                    if n:
                        log.info("清理 %s 天前的订单: %s 条", self.cfg.order_keep_days, n)
            except Exception:
                log.exception("过期任务异常")

    def _usdt_loop(self):
        while not self._stop.wait(self.cfg.usdt_poll_seconds):
            try:
                self.poll_usdt_once()
            except Exception:
                log.exception("USDT 监听异常")

    # ================================================================ 分发
    def dispatch(self, upd: dict):
        if "callback_query" in upd:
            self.on_callback(upd["callback_query"])
        elif "message" in upd:
            self.on_message(upd["message"])

    # ================================================================ 消息
    def on_message(self, msg: dict):
        chat = msg.get("chat") or {}
        frm = msg.get("from") or {}
        chat_id = chat.get("id")
        uid = frm.get("id")
        # 文件消息的说明文字在 caption 里，不是 text
        text = (msg.get("text") or msg.get("caption") or "").strip()
        if not chat_id or not uid:
            return
        first_time = not self.store.has_user(uid)
        log.info("收到消息 uid=%s lang=%s 新用户=%s text=%r", uid,
                 frm.get("language_code"), first_time, text[:60])
        if (first_time and not self.is_admin(uid)
                and getattr(self.cfg, "block_anon_users", False)
                and not (frm.get("username") or "").strip()):
            # 只接待有用户名的号：刷量的小号基本都没设用户名
            self.store.add_blocked(uid, "", frm.get("first_name") or "")
            return
        if first_time and not self.is_admin(uid) and not self._accept_new_user():
            # 新用户限速：超出配额直接丢弃并在后台留痕，不进用户表、不回复
            self.store.add_blocked(uid, frm.get("username") or "", frm.get("first_name") or "")
            return
        # 人机验证闸门：没通过验证的人**不进用户表**，也就不算正常用户
        if (getattr(self.cfg, "verify_new_users", True) and first_time
                and not self.is_admin(uid)):
            if not self.store.get_challenge(uid):   # 已经出过题就别刷屏，等他点
                self._send_challenge(chat_id, uid)
            return
        self.store.touch_user(uid, frm.get("username") or "", frm.get("first_name") or "")
        if self.is_admin(uid):
            self.store.set_user_verified(uid)
        # 给买家的每条消息贴一个表情：长按弹出的那排表情是客户端界面，
        # 机器人改不了；能做的只是自己贴一个上去。
        self._react(chat_id, msg.get("message_id"), ui.REACT_INCOMING)

        # 管理员交互向导优先消费输入（回复按钮/发图/发文件）
        if self.is_admin(uid) and self.flow.get(uid):
            if self.flow_handle_message(msg, uid, text):
                return

        if msg.get("document") and text.lower().startswith("/addstock"):
            if self.is_admin(uid):
                self.admin_add_stock_file(msg, text)
            return

        if not text.startswith("/"):
            self.show_catalog(chat_id, uid)
            return

        command, _, args = text.partition(" ")
        command = command.split("@")[0].lower()
        args = args.strip()
        handler = {
            "/start": self.cmd_start,
            "/help": self.cmd_help,
            "/orders": self.cmd_orders,
            "/admin": self.cmd_admin,
            "/cancel": self.cmd_cancel,
            "/addproduct": self.cmd_addproduct,
            "/addstock": self.cmd_addstock,
            "/unlimited": self.cmd_unlimited,
            "/stats": self.cmd_stats,
            "/visitors": self.cmd_visitors,
            "/order": self.cmd_order,
            "/find": self.cmd_find,
            "/broadcast": self.cmd_broadcast,
        }.get(command)
        if handler is None:
            self.send(chat_id, "未知指令，发送 /help 查看用法。")
            return
        handler(chat_id, uid, args)

    # ================================================================ 用户指令
    def cmd_start(self, chat_id, uid, args=""):
        # 防刷：僵尸号会在几秒内反复 /start，冷却期内直接忽略，不发任何消息
        now_ts = time.time()
        last = self._last_start.get(uid, 0.0)
        cooldown = max(0, int(getattr(self.cfg, "start_cooldown", 60)))
        if not self.is_admin(uid) and cooldown and now_ts - last < cooldown:
            return
        if len(self._last_start) > 20000:      # 防止字典无限膨胀
            self._last_start.clear()
        self._last_start[uid] = now_ts
        self.show_catalog(chat_id, uid)

    def show_catalog(self, chat_id, uid):
        products = self.store.products()
        intro = self.store.get_setting("intro", ui.default_intro(self.cfg))
        text, keyboard = ui.product_list(self.cfg, intro, products, self.store.stock_count,
                                        mau=self.store.active_users(30),
                                        attrs_of=self.store.product_attrs)
        if self.is_admin(uid):
            keyboard["inline_keyboard"].append([{"text": "管理后台", "callback_data": "adm:home"}])
        if not products and not self.is_admin(uid):
            text += "\n\n商店正在备货中，请稍后再来。"
        banner = (self.store.get_setting("banner", "") or "").strip()
        if banner:
            try:
                self.api.send_photo(chat_id, banner, caption=text, keyboard=keyboard)
                return
            except TgError as exc:
                log.warning("店铺图片发送失败，退回纯文本: %s", exc)
        self.send(chat_id, text, keyboard)

    def cmd_help(self, chat_id, uid, args=""):
        text = ui.HELP_TEXT
        self.send(chat_id, text, kb([[("进店选购", "cat")]]))

    def cmd_orders(self, chat_id, uid, args=""):
        text, keyboard = ui.my_orders_text(self.store.user_orders(uid))
        self.send(chat_id, text, keyboard)

    # ================================================================ 回调
    def on_callback(self, cb: dict):
        _from = cb.get("from") or {}
        log.info("点按钮 uid=%s data=%s", _from.get("id"), str(cb.get("data"))[:40])
        data = cb.get("data") or ""
        uid = (cb.get("from") or {}).get("id")
        cq_id = cb.get("id")
        note = ""
        if data.startswith("vf:"):
            self._cb_verify(cb, data)
            return
        if (getattr(self.cfg, "verify_new_users", True) and not self.is_admin(uid)
                and not self.store.has_user(uid)):
            try:
                self.api.answer_callback_query(cq_id, "请先完成人机验证")
            except TgError:
                pass
            if not self.store.get_challenge(uid):
                chat = ((cb.get("message") or {}).get("chat") or {}).get("id") or uid
                self._send_challenge(chat, uid)
            return
        try:
            if data == "cat":
                products = self.store.products()
                intro = self.store.get_setting("intro", ui.default_intro(self.cfg))
                text, keyboard = ui.product_list(self.cfg, intro, products, self.store.stock_count,
                                        mau=self.store.active_users(30),
                                        attrs_of=self.store.product_attrs)
                if self.is_admin(uid):
                    keyboard["inline_keyboard"].append(
                        [{"text": "管理后台", "callback_data": "adm:home"}]
                    )
                banner = (self.store.get_setting("banner", "") or "").strip()
                self._render_media(cb, banner, text, keyboard)
            elif data == "my":
                text, keyboard = ui.my_orders_text(self.store.user_orders(uid))
                self._render(cb, text, keyboard)
            elif data == "help":
                text = ui.HELP_TEXT
                self._render(cb, text, kb([[("返回", "cat")]]))
            elif data.startswith("p:"):
                self._cb_product(cb, int(data.split(":")[1]))
            elif data.startswith("buy:"):
                self._cb_buy(cb, int(data.split(":")[1]))
            elif data.startswith("q:"):
                _, pid, qty = data.split(":")
                self._cb_qty(cb, int(pid), int(qty), uid)
            elif data.startswith("pm:"):
                _, pid, qty, method = data.split(":")
                self._cb_pay_method(cb, int(pid), int(qty), method, uid)
            elif data.startswith("chk:"):
                note = self._cb_check(cb, data[4:], uid)
            elif data.startswith("od:"):
                note = self._cb_resend(cb, data[3:], uid)
            elif data.startswith("cancel:"):
                note = self._cb_cancel(cb, data[7:], uid)
            elif data.startswith("adm:"):
                note = self.admin_callback(cb, data[4:])
            else:
                note = "操作已失效"
        except (ValueError, IndexError):
            note = "操作已失效"
        finally:
            try:
                self.api.answer_callback(cq_id, note)
            except TgError:
                pass

    def _cb_product(self, cb, pid: int):
        p = self.store.product(pid)
        if not p or not p["active"]:
            self._render(cb, "商品不存在或已下架。", kb([[("返回", "cat")]]))
            return
        text, keyboard = ui.product_card(
            self.cfg, p, self.store.stock_count(pid), self.store.sold_count(pid),
            self.store.product_attrs(pid),
        )
        self._show_product_media(cb, p, text, keyboard)

    def _show_product_media(self, cb, p, text: str, keyboard):
        """商品详情：多条媒体走相册，单图原地换图，单视频直接发视频，没有媒体就纯文字。"""
        items = [dict(r) for r in self.store.media_list(p["id"])]
        if not items:
            cover = (p["photo"] or "").strip()
            if cover:
                items = [{"kind": "photo", "file_id": cover}]
        msg = cb.get("message") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        mid = msg.get("message_id")
        if not items:
            self._render(cb, text, keyboard)
            return
        if len(items) == 1:
            it = items[0]
            if it["kind"] == "photo":
                self._render_media(cb, it["file_id"], text, keyboard)
                return
            # 单条视频：视频消息带按钮，清掉旧消息再发
            self._drop_message(chat_id, mid)
            try:
                self.api.send_video(chat_id, it["file_id"], text, keyboard)
            except TgError as exc:
                log.warning("视频发送失败: %s", exc)
                self.send(chat_id, text, keyboard)
            return
        # 多条：相册不能带按钮，先发相册，再发一张带按钮的卡片
        self._drop_message(chat_id, mid)
        try:
            self.api.send_media_group(chat_id, items)
        except TgError as exc:
            log.warning("相册发送失败: %s", exc)
        self.send(chat_id, text, keyboard)

    def _drop_message(self, chat_id, mid):
        if chat_id and mid:
            try:
                self.api.delete_message(chat_id, mid)
            except TgError:
                pass

    def _cb_buy(self, cb, pid: int):
        p = self.store.product(pid)
        stock = self.store.stock_count(pid) if p else 0
        unlimited = bool(p and p["unlimited"])
        if not p or not p["active"] or (stock <= 0 and not unlimited):
            self._render(cb, "这个商品刚被抢光了，看看别的吧。", kb([[("返回商店", "cat")]]))
            return
        if not self.cfg.pay_methods():
            self._render(cb, "商店还没配置支付方式，请联系客服。",
                         kb([[("返回商品", f"p:{pid}")]]))
            return
        self._render(cb, ui.choose_pay_text(p, 1, self.cfg),
                     ui.pay_buttons(self.cfg, pid, 1))

    def _cb_qty(self, cb, pid: int, qty: int, uid: int):
        """兼容旧的「选数量」按钮：现在所有商品固定 1 份，直接进支付。"""
        self._cb_buy(cb, pid)

    def _cb_pay_method(self, cb, pid: int, qty: int, method: str, uid: int):
        p = self.store.product(pid)
        if not p or not p["active"]:
            self._render(cb, "商品不存在或已下架。", kb([[("返回", "cat")]]))
            return
        if method not in self.cfg.pay_methods():
            self._render(cb, "该支付方式当前不可用。", kb([[("返回", "cat")]]))
            return
        username = ((cb.get("from") or {}).get("username") or "")
        order, err = self.store.create_order(
            uid, username, pid, qty, method, self.cfg.order_ttl_minutes, self.cfg.max_qty
        )
        if err:
            self._render(cb, f"下单失败：{err}", kb([[("返回", "cat")]]))
            return
        self.send_order_pay(cb, order)

    def send_order_pay(self, cb, order):
        chat_id = ((cb.get("message") or {}).get("chat") or {}).get("id")
        target = chat_id or order["user_id"]
        if order["pay_method"] == "usdt":
            text, keyboard = ui.usdt_pay_text(order, self.cfg)
            self.send(target, text, keyboard)
            return
        # 先试 mapi 下单：拿到支付地址后自己生成二维码发过去，买家不用跳浏览器
        info, why = pay.epay_mapi(self.cfg, order, client_ip=self._client_ip())
        if info:
            try:
                png = qr.png_bytes(info["payurl"])
            except (ValueError, Exception) as exc:  # 生成失败就退回链接
                log.warning("二维码生成失败，退回链接: %s", exc)
            else:
                try:
                    sent = self.api.send_photo_bytes(
                        target, png, ui.qr_pay_text(order, self.cfg),
                        ui.qr_buttons(info["payurl"], order["no"]))
                except TgError as exc:
                    log.warning("二维码发送失败，退回链接: %s", exc)
                else:
                    if isinstance(sent, dict):
                        self._react(target, sent.get("message_id"), "⏳")
                    return
        else:
            log.warning("mapi 下单失败，退回页面跳转: %s", why)
        url = pay.epay_pay_url(self.cfg, order)
        text, keyboard = ui.epay_pay_text(order, url, self.cfg)
        self.send(target, text, keyboard)

    def _client_ip(self) -> str:
        """网关要 clientip；用 PUBLIC_URL 里的主机名，取不到就给 127.0.0.1。"""
        host = (self.cfg.public_url or "").split("//")[-1].split("/")[0].split(":")[0]
        return host or "127.0.0.1"

    # ---------------------------------------------------------------- 查询/取消
    def _cb_check(self, cb, no: str, uid: int) -> str:
        order = self.store.order(no)
        if not order:
            return "订单不存在"
        if not (order["user_id"] == int(uid) or self.is_admin(uid)):
            return "这不是你的订单"
        if order["status"] == "delivered":
            self.resend_delivery(order)
            self._react((cb.get("message") or {}).get("chat", {}).get("id"),
                        (cb.get("message") or {}).get("message_id"), "✅")
            return "已重新发送"
        if order["status"] == "paid":
            self.deliver_order(order)
            return "已发货"
        if order["status"] == "paid_no_stock":
            return "已到账但缺货，管理员会尽快处理"
        if order["status"] == "pending" and order["pay_method"] == "usdt":
            try:
                self.poll_usdt_once()
            except Exception:
                log.exception("手动查账失败")
            order = self.store.order(no)
            if order["status"] in ("paid", "delivered"):
                self.deliver_order(order)
                note = "已收到转账，正在发货"
                return note
            self._render(cb, ui.usdt_pay_text(order, self.cfg)[0],
                         ui.usdt_pay_text(order, self.cfg)[1])
            return "暂未查到转账，请稍等几秒"
        if order["status"] == "expired":
            return "订单已过期，请重新下单"
        self._render(cb, ui.order_header(order),
                     kb([[("刷新状态", f"chk:{no}")], [("返回商店", "cat")]]))
        return "还未收到支付回调，付款后请稍等"

    def _cb_resend(self, cb, no: str, uid: int) -> str:
        """买家在「我的订单」里点一条，原样再发一次货。"""
        order = self.store.order(no)
        if not order:
            return "订单不存在"
        if not (order["user_id"] == int(uid) or self.is_admin(uid)):
            return "这不是你的订单"
        if order["status"] != "delivered":
            return "这一单还没发货"
        if not self.resend_delivery(order):
            return "发货记录已丢失，请联系店主"
        return "已重新发送"

    def _cb_cancel(self, cb, no: str, uid: int) -> str:
        order = self.store.order(no)
        if not order:
            return "订单不存在"
        if not (order["user_id"] == int(uid) or self.is_admin(uid)):
            return "这不是你的订单"
        if order["status"] != "pending":
            return "订单当前状态不可取消"
        self.store.cancel_order(order["id"])
        self._render(cb, f"订单 <code>{no}</code> 已取消。", kb([[("返回商店", "cat")]]))
        return "已取消"

    # ================================================================ 支付入账
    def notify_epay(self, form: dict) -> str:
        """易支付异步回调。返回给网关的纯文本。"""
        ok, why = pay.epay_verify(self.cfg, form)
        if not ok:
            log.warning("易支付回调验签失败: %s %s", why, form)
            self.store.audit("epay", "notify_reject", why)
            return "fail"
        no = str(form.get("out_trade_no") or "")
        money = str(form.get("money") or "0")
        order, result = self.store.mark_paid(
            no, pay_ref=str(form.get("trade_no") or ""), paid_cents=pay.money_to_cents(money)
        )
        if result == "not_found":
            self.store.audit("epay", "notify_unknown", no)
            return "fail"
        if result == "amount_mismatch":
            self.store.audit("epay", "notify_amount_mismatch", f"{no} paid={money}")
            self.alert_admins(f"回调金额不符\n订单 <code>{no}</code> 应付 "
                              f"{ui.cny(order['amount_cents'])}，实付 {money}")
            return "fail"
        if result in ("cancelled",):
            self.alert_admins(f"已取消订单收到付款：<code>{no}</code> {money}")
            return "fail"
        if result == "ok":
            self.deliver_order(order)
        return "success"

    def deliver_order(self, order) -> bool:
        ok, items, why = self.store.fulfill(order["id"])
        order = self.store.order(order["no"])
        if not ok:
            if why == "no_stock":
                self.send(order["user_id"],
                          f"订单 <code>{order['no']}</code> 已付款，但库存刚好不足。\n"
                          "已通知管理员补货，补货后会自动重发；也可以联系客服退款。")
                self.alert_admins(
                    f"<b>缺货订单</b>\n订单 <code>{order['no']}</code>\n"
                    f"商品 {ui.esc(order['product_name'])} × {order['qty']}\n"
                    f"买家 <code>{order['user_id']}</code>\n请补货后执行 /order {order['no']}")
            return False
        sent = self.send(order["user_id"], ui.delivery_text(order, items))
        if isinstance(sent, dict):
            self._react(order["user_id"], sent.get("message_id"), "🎉")
        for it in items:
            if it.get("kind") == "file":
                try:
                    self.api.send_document(
                        order["user_id"], it["content"],
                        caption=f"订单 {order['no']}")
                except TgError as exc:
                    log.warning("发送文件失败 %s: %s", order["no"], exc)
                    self.send(order["user_id"], f"文件发送失败，请联系客服提供订单号 {order['no']}")
        log.info("已发货 %s", order["no"])
        return True

    def resend_delivery(self, order):
        rows = self.store.conn().execute(
            "SELECT * FROM deliveries WHERE order_id=? ORDER BY id", (order["id"],)
        ).fetchall()
        items = [{"kind": r["kind"], "content": r["content"]} for r in rows]
        if not items:
            return False
        sent = self.send(order["user_id"], ui.delivery_text(order, items))
        if isinstance(sent, dict):
            self._react(order["user_id"], sent.get("message_id"), "🎉")
        for it in items:
            if it["kind"] == "file":
                try:
                    self.api.send_document(order["user_id"], it["content"])
                except TgError:
                    pass
        self.store.audit("bot", "resend", order["no"])
        return True

    def alert_admins(self, text):
        for admin in self.cfg.admin_ids:
            self.send(admin, text)

    # ================================================================ USDT 监听
    def poll_usdt_once(self, transfers: list[dict] | None = None) -> int:
        orders = [dict(r) for r in self.store.usdt_pending()]
        if not orders:
            return 0
        if transfers is None:
            client = pay.TronGrid(api_key=self.cfg.trongrid_key)
            since_ms = (min(o["created_at"] for o in orders) - 600) * 1000
            transfers = client.incoming_usdt(self.cfg.usdt_address, since_ms)
        used = {
            r["pay_ref"]
            for r in self.store.conn().execute(
                "SELECT pay_ref FROM orders WHERE pay_method='usdt' AND pay_ref IS NOT NULL"
            )
        }
        used |= set()
        delivered = 0
        guard = 0
        while guard < 20:
            guard += 1
            order, tx = pay.match_usdt_payment(transfers, orders, self.cfg.usdt_address, used)
            if not order:
                break
            used.add(tx["txid"])
            row, result = self.store.mark_paid(
                order["no"], pay_ref=tx["txid"], paid_micro=tx["micro"]
            )
            if result == "ok" or result == "already":
                if result == "ok":
                    self.deliver_order(row)
                    delivered += 1
                orders = [o for o in orders if o["no"] != order["no"]]
            elif result == "amount_mismatch":
                self.alert_admins(f"USDT 金额不符：{order['no']} 收到 {tx['micro']}")
                orders = [o for o in orders if o["no"] != order["no"]]
            else:
                orders = [o for o in orders if o["no"] != order["no"]]
        return delivered
