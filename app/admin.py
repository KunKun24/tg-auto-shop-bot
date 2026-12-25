# telegram BOT开发认准 @sad1881
"""管理后台（作为 App 的 mixin）：面板按钮化 + 对话式向导。不用 emoji。"""
from __future__ import annotations

import logging
import threading
import time

from . import pay, ui
from .tg import TgError, kb

log = logging.getLogger("shop.admin")

CANCEL_WORDS = ("/cancel", "取消", "不做了", "/quit")


class AdminMixin:
    # ================================================================ 指令入口
    def _need_admin(self, chat_id, uid) -> bool:
        if self.is_admin(uid):
            return True
        self.send(chat_id, "该指令仅管理员可用。")
        return False

    def cmd_admin(self, chat_id, uid, args=""):
        if not self._need_admin(chat_id, uid):
            return
        self._flow_done(uid)
        self.send(chat_id, self._panel_text(), self._panel_kb())

    def cmd_cancel(self, chat_id, uid, args=""):
        if self.flow.pop(uid, None):
            self.send(chat_id, "已取消当前操作。")
        else:
            self.send(chat_id, "当前没有进行中的操作。")

    # ================================================================ 面板
    def _panel_text(self) -> str:
        s = self.store.stats()
        lines = [
            "<b>管理后台</b>",
            "",
            f"今日　{s['today_count']} 单 · <b>{ui.cny(s['today_cents'])}</b>",
            f"累计　{s['delivered_count']} 单 · {ui.cny(s['delivered_cents'])}",
            f"待支付 {s['pending']}　缺货 {s['paid_no_stock']}　用户 {s['users']}　拦截 {s.get('blocked', 0)}",
            f"月活　近 30 天 <b>{s['mau']}</b> 人 · 近 24 小时 {s['dau']} 人",
        ]
        if s["low_stock"]:
            names = "、".join(f"{x['name']}({x['n']})" for x in s["low_stock"][:3])
            lines += ["", f"低库存：{names}"]
        return "\n".join(lines)

    def _panel_kb(self) -> dict:
        return kb([
            [("新增商品", "adm:new"), ("商品管理", "adm:prod")],
            [("订单", "adm:orders"), ("统计", "adm:stats"), ("用户", "adm:users")],
            [("访客过滤", "adm:visitors")],
            [("店铺介绍", "adm:intro"), ("店铺图片", "adm:banner")],
            [("高级表情", "adm:emo"), ("群发公告", "adm:bcast")],
            [("群发商品", "adm:pcast")],
            [("全部不限量", "adm:unlall")],
            [("回商店", "cat")],
        ])

    # ================================================================ 高级表情
    def _emoji_text(self) -> str:
        cur = ui.emoji_map()
        lines = [
            "<b>高级表情</b>",
            "",
            "把这些位置的普通 emoji 换成高级表情（自定义表情）。",
            "支持高级表情的客户端会显示彩色动图，其他客户端显示原来的普通 emoji。",
            "",
        ]
        for slot, label in ui.EMOJI_SLOTS.items():
            eid = cur.get(slot) or ""
            lines.append(f"{label}　" + ("已设置　<code>" + eid + "</code>" if eid else "未设置"))
        lines += ["", "<i>在 Telegram 里发一个含高级表情的消息给机器人即可设置。</i>"]
        return "\n".join(lines)

    def _emoji_kb(self) -> dict:
        rows = []
        cur = ui.emoji_map()
        for slot, label in ui.EMOJI_SLOTS.items():
            mark = "✓ " if cur.get(slot) else ""
            rows.append([(f"{mark}设置 {label}", f"adm:emopick:{slot}")])
        if cur:
            rows.append([("全部清除", "adm:emoclr")])
        rows.append([("返回", "adm:home")])
        return kb(rows)

    # ================================================================ 商品列表
    def _products_text(self) -> tuple[str, dict]:
        products = self.store.products(include_inactive=True)
        if not products:
            return ("<b>商品管理</b>\n\n还没有商品，点下面按钮添加第一个。",
                    kb([[("新增商品", "adm:new")], [("返回", "adm:home")]]))
        lines = ["<b>商品管理</b>", ""]
        rows = []
        for p in products:
            pid = p["id"]
            n = self.store.stock_count(pid)
            stock_txt = "不限量" if p["unlimited"] else str(n)
            flag = "（已下架）" if not p["active"] else ""
            pic = "　有封面" if (p["photo"] or "").strip() else ""
            lines.append(
                f"<b>{pid}</b>　{ui.esc(p['name'])}{flag}\n"
                f"　　{ui.cny(p['price_cents'])}　库存 {stock_txt}　"
                f"已售 {self.store.sold_count(pid)}{pic}"
            )
            rows.append([(f"{pid}　{ui.esc(p['name'])[:18]}", f"adm:mg:{pid}")])
        rows.append([("新增商品", "adm:new")])
        rows.append([("返回", "adm:home")])
        return "\n".join(lines), kb(rows)

    def _product_admin_text(self, p) -> str:
        pid = p["id"]
        kinds = {
            r["kind"]: int(r["n"])
            for r in self.store.conn().execute(
                "SELECT kind, COUNT(*) AS n FROM stock WHERE product_id=? GROUP BY kind", (pid,)
            )
        }
        stock_txt = "不限量" if p["unlimited"] else f"{self.store.stock_count(pid)} 份"
        lines = [
            f"<b>{pid}　{ui.esc(p['name'])}</b>",
            "",
            f"价格　　{ui.cny(p['price_cents'])}",
            f"库存　　{stock_txt}",
            f"已售　　{self.store.sold_count(pid)} 份",
            f"不限量　{'开' if p['unlimited'] else '关'}",
            f"状态　　{'上架中' if p['active'] else '已下架'}",
            f"封面　　{'已设置' if (p['photo'] or '').strip() else '未设置'}",
            f"媒体　　{self._media_summary(pid)}",
            f"内容　　卡密 {kinds.get('text', 0)} 条 · 文件 {kinds.get('file', 0)} 个",
        ]
        attrs = self.store.product_attrs(pid)
        vals = [(f, (attrs.get(f) or "").strip()) for f in ui.ATTR_FIELDS]
        if any(v for _, v in vals):
            lines += ["", "<b>商品资料</b>"]
            for f, v in vals:
                if v:
                    lines.append(f"{f}：{ui.esc(v)}")
        if p["description"]:
            lines += ["", f"<i>{ui.esc(p['description'])[:200]}</i>"]
        return "\n".join(lines)

    def _media_summary(self, pid: int) -> str:
        items = self.store.media_list(pid)
        if not items:
            return "未添加（可加多张图片或视频）"
        n_photo = sum(1 for i in items if i["kind"] == "photo")
        n_video = len(items) - n_photo
        return f"图片 {n_photo} · 视频 {n_video}（最多 10 条）"

    def _product_admin_kb(self, p) -> dict:
        pid = p["id"]
        return kb([
            [("补卡密", f"adm:stock:{pid}"), ("传文件", f"adm:file:{pid}")],
            [("更换源码包", f"adm:repl:{pid}"), ("提取源码包", f"adm:dump:{pid}")],
            [("改名称", f"adm:name:{pid}"), ("改简介", f"adm:desc:{pid}")],
            [("改资料", f"adm:attrs:{pid}"), ("改价格", f"adm:price:{pid}")],
            [("设封面", f"adm:photo:{pid}")],
            self._media_row(pid),
            [(f"不限量 {'关' if p['unlimited'] else '开'}", f"adm:unl:{pid}")],
            [("下架" if p["active"] else "上架", f"adm:toggle:{pid}"),
             ("买家视角", f"adm:prev:{pid}")],
            [("删除商品", f"adm:del:{pid}")],
            [("返回商品列表", "adm:prod")],
        ])

    def _media_row(self, pid: int) -> list:
        row = [("加图片/视频", f"adm:media:{pid}")]
        if self.store.media_list(pid):
            row.append(("清空媒体", f"adm:mediaclr:{pid}"))
        return row

    def _show_product_admin(self, cb, pid: int) -> bool:
        p = self.store.product(pid)
        if not p:
            self._render(cb, "商品不存在。", kb([[("返回", "adm:prod")]]))
            return False
        self._render(cb, self._product_admin_text(p), self._product_admin_kb(p))
        return True

    # ================================================================ 文本指令（兼容）
    def cmd_addproduct(self, chat_id, uid, args=""):
        if not self._need_admin(chat_id, uid):
            return
        parts = [x.strip() for x in args.split("|")]
        if len(parts) < 2 or not parts[0]:
            self.send(chat_id, "用法：<code>/addproduct 名称 | 价格 | 描述</code>\n"
                               "或发 /admin 点「新增商品」按步骤填写。")
            return
        try:
            cents = int(round(float(parts[1]) * 100))
        except ValueError:
            self.send(chat_id, "价格必须是数字，例如 29.9")
            return
        desc = parts[2] if len(parts) > 2 else ""
        try:
            pid = self.store.add_product(parts[0], cents, desc)
            self.store.set_product_unlimited(pid, True)   # 商品统一不限量
        except ValueError as exc:
            self.send(chat_id, f"创建失败：{exc}")
            return
        self.store.audit(f"admin:{uid}", "add_product", f"{pid} {cents}")
        self.send(chat_id, f"已创建商品 {pid}　<b>{ui.esc(parts[0])}</b> · {ui.cny(cents)}\n"
                           "发 /admin 给它补内容、设封面。")

    def cmd_addstock(self, chat_id, uid, args=""):
        if not self._need_admin(chat_id, uid):
            return
        pid_text, _, rest = args.partition(" ")
        try:
            pid = int(pid_text)
        except ValueError:
            self.send(chat_id, "用法：<code>/addstock 商品ID 卡密</code>（可多行）\n"
                               "或 /admin → 商品 → 补卡密。")
            return
        p = self.store.product(pid)
        if not p:
            self.send(chat_id, f"商品 {pid} 不存在")
            return
        lines = [ln.strip() for ln in rest.splitlines() if ln.strip()]
        if not lines:
            self.send(chat_id, "内容为空。")
            return
        n = self.store.add_stock_bulk(pid, lines)
        self.store.audit(f"admin:{uid}", "add_stock", f"{pid} +{n}")
        self.send(chat_id, f"已为「{ui.esc(p['name'])}」补充 {n} 条，"
                           f"当前可用 {self.store.stock_count(pid)} 条。")

    def cmd_unlimited(self, chat_id, uid, args=""):
        if not self._need_admin(chat_id, uid):
            return
        parts = args.split()
        if len(parts) < 2:
            self.send(chat_id, "用法：<code>/unlimited 商品ID on|off</code>")
            return
        try:
            pid = int(parts[0])
        except ValueError:
            self.send(chat_id, "商品 ID 必须是数字。")
            return
        p = self.store.product(pid)
        if not p:
            self.send(chat_id, f"商品 {pid} 不存在")
            return
        on = parts[1].lower() in ("on", "1", "true", "yes", "开")
        self.store.set_product_unlimited(pid, on)
        self.store.audit(f"admin:{uid}", "set_unlimited", f"{pid} {int(on)}")
        self.send(chat_id, f"商品 {pid} 不限量：{'开' if on else '关'}")

    def admin_add_stock_file(self, msg: dict, text: str):
        uid = (msg.get("from") or {}).get("id")
        chat_id = (msg.get("chat") or {}).get("id")
        doc = msg.get("document") or {}
        pid_text = text.split(" ", 1)[1].strip() if " " in text else ""
        try:
            pid = int(pid_text)
        except ValueError:
            self.send(chat_id, "用法：把文件发给机器人，说明写 <code>/addstock 商品ID</code>")
            return
        if not self.store.product(pid):
            self.send(chat_id, f"商品 {pid} 不存在")
            return
        self._save_stock_file(chat_id, uid, pid, doc, auto_unlimited=True)

    def _save_stock_file(self, chat_id, uid, pid: int, doc: dict, auto_unlimited: bool = True):
        sid = self.store.add_stock(pid, "file", doc.get("file_id", ""), doc.get("file_name", ""))
        if auto_unlimited:
            self.store.set_product_unlimited(pid, True)
        self.store.audit(f"admin:{uid}", "add_stock_file", f"{pid} stock={sid}")
        p = self.store.product(pid)
        self.send(
            chat_id,
            f"文件已挂到「{ui.esc(p['name'])}」。\n\n"
            f"{ui.esc(doc.get('file_name') or '文件')}\n"
            "已自动开启不限量：这个文件可以无限次卖出。\n"
            f"当前可用文件 {self.store.stock_count(pid)} 个。",
            kb([[("商品设置", f"adm:mg:{pid}"), ("回后台", "adm:home")]]),
        )

    # ================================================================ 群发商品
    def _pcast_list_kb(self, rows) -> dict:
        buttons = []
        for idx, p in enumerate(rows, 1):
            label = f"{idx}　{p['name']}　{ui.cny(p['price_cents'])}"
            if not p["active"]:
                label += "（已下架）"
            buttons.append([(label[:60], f"adm:pcast:{p['id']}")])
        buttons.append([("回后台", "adm:home")])
        return kb(buttons)

    def _broadcast_product(self, chat_id, uid, pid: int) -> int:
        """把商品卡群发给所有已验证用户；人多时丢到后台线程，避免卡住轮询。"""
        p = self.store.product(pid)
        if not p:
            return 0
        text = self._pcast_text(p)
        _card, keyboard = ui.product_card(
            self.cfg, p, self.store.stock_count(pid), self.store.sold_count(pid),
            self.store.product_attrs(pid),
        )
        targets = self.store.all_user_ids()
        self.store.audit(f"admin:{uid}", "broadcast_product", f"{pid} users={len(targets)}")
        if len(targets) > 30:
            threading.Thread(target=self._pcast_worker,
                             args=(chat_id, pid, text, keyboard, targets), daemon=True).start()
            self.send(chat_id, f"已开始后台群发，共 {len(targets)} 人，发完我会回报。",
                      kb([[("回后台", "adm:home")]]))
        else:
            self._pcast_worker(chat_id, pid, text, keyboard, targets)
        return len(targets)

    def _pcast_items(self, p) -> list[dict]:
        """群发用的媒体清单：优先商品的多图/视频，没有就用封面图。"""
        items = [dict(r) for r in self.store.media_list(p["id"])]
        if not items:
            cover = ((p["photo"] if p else "") or "").strip()
            if cover:
                items = [{"kind": "photo", "file_id": cover}]
        return items

    def _pcast_text(self, p) -> str:
        card, _kb = ui.product_card(
            self.cfg, p, self.store.stock_count(p["id"]), self.store.sold_count(p["id"]),
            self.store.product_attrs(p["id"]),
        )
        head = ("<b>上新通知</b>\n"
                f"<i>{ui.esc(p['name'])} 刚上架，点下方按钮看详情并下单。</i>\n"
                f"{ui.DIV}\n\n")
        return head + card

    def _pcast_send(self, chat_id, items: list[dict], text: str, keyboard):
        if not items:
            self.api.send_message(chat_id, text, keyboard=keyboard)
            return
        if len(items) == 1:
            it = items[0]
            if len(text) > 1000:      # 说明文字太长会超过 caption 上限，拆成两条发
                try:
                    if it["kind"] == "video":
                        self.api.send_video(chat_id, it["file_id"], "", None)
                    else:
                        self.api.send_photo(chat_id, it["file_id"], caption="", keyboard=None)
                except TgError as exc:
                    log.warning("群发媒体失败 uid=%s: %s", chat_id, exc)
                self.api.send_message(chat_id, text, keyboard=keyboard)
                return
            if it["kind"] == "video":
                self.api.send_video(chat_id, it["file_id"], text, keyboard)
            else:
                self.api.send_photo(chat_id, it["file_id"], caption=text, keyboard=keyboard)
            return
        # 相册不能带按钮：先发相册，再补一条带按钮的卡片
        try:
            self.api.send_media_group(chat_id, items)
        except TgError as exc:
            log.warning("群发相册失败 uid=%s: %s", chat_id, exc)
        self.api.send_message(chat_id, text, keyboard=keyboard)

    def _pcast_worker(self, chat_id, pid: int, text: str, keyboard, targets: list[int]):
        p = self.store.product(pid)
        items = self._pcast_items(p) if p else []
        sent = failed = 0
        for t in targets:
            try:
                self._pcast_send(t, items, text, keyboard)
                sent += 1
            except TgError as exc:
                failed += 1
                log.warning("群发商品失败 uid=%s: %s", t, exc)
            time.sleep(0.05)     # 给 Telegram 留点余地，避免触发限流
        if chat_id:
            self.send(chat_id, f"群发完成：成功 {sent} 人，失败 {failed} 人。",
                      kb([[("回后台", "adm:home")]]))

    def _back_to_product(self, chat_id, pid: int, note: str):
        p = self.store.product(pid)
        if not p:
            self.send(chat_id, note, kb([[("返回商品列表", "adm:prod")]]))
            return
        self.send(chat_id, f"{note}\n\n" + self._product_admin_text(p),
                  self._product_admin_kb(p))

    def _replace_stock_file(self, chat_id, uid, pid: int, doc: dict):
        try:
            self.store.replace_stock(pid, "file", doc.get("file_id", ""), doc.get("file_name", ""))
        except ValueError as exc:
            self.send(chat_id, f"替换失败：{exc}")
            return
        self.store.set_product_unlimited(pid, True)
        self.store.audit(f"admin:{uid}", "replace_stock_file", f"{pid} {doc.get('file_name', '')}")
        self._back_to_product(
            chat_id, pid,
            f"源码包已换成新的：{ui.esc(doc.get('file_name') or '文件')}\n"
            "旧的发货文件已下架（已买家的历史记录不受影响），并自动保持不限量。",
        )

    # ================================================================ 统计 / 订单
    def cmd_stats(self, chat_id, uid, args=""):
        if not self._need_admin(chat_id, uid):
            return
        s = self.store.stats()
        text = (
            "<b>经营统计</b>\n\n"
            f"今日　{s['today_count']} 单 · {ui.cny(s['today_cents'])}\n"
            f"累计　{s['delivered_count']} 单 · {ui.cny(s['delivered_cents'])}\n"
            f"待支付 {s['pending']} · 缺货 {s['paid_no_stock']}\n"
            f"用户　累计 {s['users']} · 近 30 天活跃 {s['mau']} · 近 24 小时 {s['dau']}"
        )
        if s["low_stock"]:
            text += "\n\n低库存：\n" + "\n".join(
                f"· {x['id']} {ui.esc(x['name'])} 剩 {x['n']}" for x in s["low_stock"]
            )
        self.send(chat_id, text, kb([[("返回", "adm:home")]]))

    # ================================================================ 访客过滤
    PAGE_BLOCKED = 8

    def _visitors_text(self, rows, page: int, total: int) -> str:
        s = self.store.stats()
        lines = [
            "<b>访客过滤</b>",
            "",
            f"放行用户　累计 <b>{s['users']}</b> 人",
            f"拦截僵尸　累计 <b>{s.get('blocked', 0)}</b> 个",
            "",
            "<i>被拦下的号没有进用户表，也不占月活；记录保留 7 天。</i>",
        ]
        if not rows:
            lines += ["", "最近没有拦截记录。"]
            return "\n".join(lines)
        lines += ["", f"<b>最近拦截</b>　共 {total} 个", ""]
        for idx, u in enumerate(rows, page * self.PAGE_BLOCKED + 1):
            name = ui.esc(u["first_name"] or "-")
            handle = f" @{ui.esc(u['username'])}" if u["username"] else " 无用户名"
            lines.append(
                f"{idx}. <code>{u['user_id']}</code>{handle}\n"
                f"　{name}　<i>{ui.ts(u['created_at'])}</i>"
            )
        return "\n".join(lines)

    def _visitors_kb(self, page: int, total: int) -> dict:
        pages = max(1, (total + self.PAGE_BLOCKED - 1) // self.PAGE_BLOCKED)
        nav = []
        if page > 0:
            nav.append(("上一页", f"adm:visitors:{page - 1}"))
        nav.append((f"{page + 1}/{pages}", f"adm:visitors:{page}"))
        if page + 1 < pages:
            nav.append(("下一页", f"adm:visitors:{page + 1}"))
        return kb([nav, [("返回后台", "adm:home")]])

    def cmd_visitors(self, chat_id, uid, args=""):
        if not self._need_admin(chat_id, uid):
            return
        rows, total = self.store.blocked_page(0, self.PAGE_BLOCKED)
        self.send(chat_id, self._visitors_text(rows, 0, total), self._visitors_kb(0, total))

    # ================================================================ 用户列表
    PAGE_USERS = 8

    def _users_page_no(self, action: str) -> int:
        try:
            return max(0, int(action[6:]))
        except (ValueError, IndexError):
            return 0

    def _users_text(self, rows, page: int, total: int) -> str:
        if not rows:
            return f"<b>用户</b>\n\n还没有用户数据。共 {total} 人"
        lines = [f"<b>用户</b>　共 {total} 人", ""]
        for idx, u in enumerate(rows, page * self.PAGE_USERS + 1):
            name = ui.esc(u["first_name"] or "-")
            handle = f" @{ui.esc(u['username'])}" if u["username"] else ""
            spent = ui.cny(u["spent_cents"]) if u["spent_cents"] else "￥0"
            lines.append(
                f"{idx}. <code>{u['user_id']}</code>{handle}\n"
                f"　{name}　订单 {u['orders_count']} 单 · 消费 {spent}\n"
                f"　<i>最近 {ui.ts(u['last_seen'])}</i>"
            )
        return "\n".join(lines)

    def _users_kb(self, page: int, total: int) -> dict:
        pages = max(1, (total + self.PAGE_USERS - 1) // self.PAGE_USERS)
        nav = []
        if page > 0:
            nav.append(("上一页", f"adm:users:{page - 1}"))
        nav.append((f"{page + 1}/{pages}", f"adm:users:{page}"))
        if page + 1 < pages:
            nav.append(("下一页", f"adm:users:{page + 1}"))
        return kb([nav, [("返回后台", "adm:home")]])

    def cmd_users(self, chat_id, uid, args=""):
        if not self._need_admin(chat_id, uid):
            return
        rows, total = self.store.users_page(0, self.PAGE_USERS)
        self.send(chat_id, self._users_text(rows, 0, total), self._users_kb(0, total))

    def cmd_order(self, chat_id, uid, args=""):
        if not self._need_admin(chat_id, uid):
            return
        o = self.store.order(args.strip())
        if not o:
            self.send(chat_id, "订单不存在")
            return
        self.send(chat_id, self._order_text(o), self._order_kb(o))

    def _buyer_name(self, o) -> str:
        u = self.store.user(o["user_id"]) or {}
        name = (u["first_name"] if u and u["first_name"] else "") or "无昵称"
        uname = (u["username"] if u and u["username"] else "") or o["username"] or ""
        return f"{name} @{uname}" if uname else f"{name}（无用户名）"

    def _buyer_line(self, o) -> str:
        """谁下的单：优先叫得出名字，再给 @用户名 和数字 ID。"""
        u = self.store.user(o["user_id"]) or {}
        name = (u["first_name"] if u and u["first_name"] else "") or "（无昵称）"
        uname = (u["username"] if u and u["username"] else "") or o["username"] or ""
        who = f"@{ui.esc(uname)}" if uname else "无用户名"
        return f"买家：<b>{ui.esc(name)}</b>　{who}\n　　　<code>{o['user_id']}</code>"

    def _order_text(self, o) -> str:
        return (
            f"<b>订单详情</b>\n\n{ui.order_header(o)}\n"
            f"支付方式：{ui.METHOD_NAMES.get(o['pay_method'], o['pay_method'])}\n"
            f"{self._buyer_line(o)}\n"
            f"支付时间：{ui.ts(o['paid_at'])}\n发货时间：{ui.ts(o['delivered_at'])}\n"
            f"支付单号：<code>{ui.esc(o['pay_ref'] or '-')}</code>"
        )

    def _order_kb(self, o) -> dict:
        rows = []
        if o["status"] in ("pending", "expired"):
            rows.append([("手动确认到账", f"adm:pay:{o['no']}")])
        if o["status"] in ("paid", "paid_no_stock", "delivered"):
            rows.append([("重新发货", f"adm:resend:{o['no']}")])
        if o["status"] in ("pending", "paid_no_stock"):
            rows.append([("取消订单", f"adm:cancel:{o['no']}")])
        rows.append([{"text": "私聊买家", "url": f"tg://user?id={o['user_id']}"}])
        rows.append([("删除订单", f"adm:delorder:{o['no']}")])
        rows.append([("返回订单列表", "adm:orders")])
        return kb(rows)

    def cmd_find(self, chat_id, uid, args=""):
        if not self._need_admin(chat_id, uid):
            return
        q = args.strip()
        if not q:
            self.send(chat_id, "用法：/find 订单号关键词 或 用户ID")
            return
        rows = self.store.conn().execute(
            "SELECT * FROM orders WHERE no LIKE ? OR user_id=? OR username LIKE ? "
            "ORDER BY id DESC LIMIT 10",
            (f"%{q}%", int(q) if q.isdigit() else -1, f"%{q}%"),
        ).fetchall()
        if not rows:
            self.send(chat_id, "没有找到相关订单。")
            return
        self.send(chat_id, self._orders_text(rows), self._orders_kb(rows))

    def _orders_text(self, rows) -> str:
        if not rows:
            return "<b>订单</b>\n\n暂无订单。"
        lines = ["<b>最近订单</b>", ""]
        for o in rows:
            lines.append(
                f"{ui.STATUS_NAMES.get(o['status'], o['status'])}　<code>{o['no']}</code>\n"
                f"　{ui.esc(o['product_name'])} ×{o['qty']} · {ui.cny(o['amount_cents'])}\n"
                f"　<i>{ui.ts(o['created_at'])} · {ui.esc(self._buyer_name(o))}</i>"
            )
        return "\n".join(lines)

    def _orders_kb(self, rows) -> dict:
        buttons = [[(f"{o['no']} {ui.STATUS_NAMES.get(o['status'], '')}", f"adm:o:{o['no']}")]
                   for o in rows[:8]]
        buttons.append([("返回", "adm:home")])
        return kb(buttons)

    def cmd_broadcast(self, chat_id, uid, args=""):
        if not self._need_admin(chat_id, uid):
            return
        text = args.strip()
        if not text:
            self.send(chat_id, "用法：/broadcast 公告内容")
            return
        users = self.store.conn().execute("SELECT user_id FROM users").fetchall()
        ok = 0
        for row in users:
            try:
                self.api.send_message(row["user_id"], f"<b>公告</b>\n\n{ui.esc(text)}")
                ok += 1
            except TgError:
                pass
        self.store.audit(f"admin:{uid}", "broadcast", f"{ok}/{len(users)}")
        self.send(chat_id, f"已发送 {ok}/{len(users)} 人。")

    # ================================================================ 向导
    def _flow_start(self, chat_id, uid, kind: str, prompt: str, **data):
        self.flow[uid] = {"kind": kind, "step": data.pop("step", ""), "data": data}
        self.send(chat_id, prompt)

    def _flow_done(self, uid):
        self.flow.pop(uid, None)

    def flow_handle_message(self, msg: dict, uid: int, text: str) -> bool:
        """返回 True 表示本条消息已被向导消费。"""
        f = self.flow.get(uid)
        if not f:
            return False
        chat_id = (msg.get("chat") or {}).get("id")
        if text in CANCEL_WORDS:
            self._flow_done(uid)
            self.send(chat_id, "已取消。", kb([[("回后台", "adm:home")]]))
            return True
        kind, step, data = f["kind"], f.get("step", ""), f.setdefault("data", {})

        if kind == "new_product":
            return self._flow_new_product(chat_id, uid, msg, text, step, data)
        if kind == "stock_text":
            return self._flow_stock_text(chat_id, uid, text, data)
        if kind == "stock_file":
            doc = msg.get("document")
            if not doc:
                self.send(chat_id, "请直接把文件发给我（或 /cancel 取消）。")
                return True
            self._flow_done(uid)
            self._save_stock_file(chat_id, uid, data["pid"], doc)
            return True
        if kind == "replace_file":
            pid = data.get("pid")
            doc = msg.get("document") or {}
            if doc.get("file_id"):
                self._flow_done(uid)
                self._replace_stock_file(chat_id, uid, pid, doc)
                return True
            if text.strip():
                self._flow_done(uid)
                try:
                    self.store.replace_stock(pid, "text", text.strip())
                except ValueError as exc:
                    self.send(chat_id, f"替换失败：{exc}")
                    return True
                self.store.set_product_unlimited(pid, True)
                self.store.audit(f"admin:{uid}", "replace_stock_text", str(pid))
                self._back_to_product(chat_id, pid, "已把发货内容换成这条卡密/链接。")
                return True
            self.send(chat_id, "请直接发<b>文件</b>，或发一段卡密/下载链接（/cancel 取消）。")
            return True
        if kind == "edit_name":
            if not text.strip():
                self.send(chat_id, "名称不能为空。")
                return True
            pid = data.get("pid")
            self._flow_done(uid)
            try:
                self.store.set_product_name(pid, text)
            except ValueError as exc:
                self.send(chat_id, f"改名失败：{exc}")
                return True
            self.store.audit(f"admin:{uid}", "rename_product", str(pid))
            self._back_to_product(chat_id, pid, "名称已更新。")
            return True
        if kind == "edit_desc":
            pid = data.get("pid")
            self._flow_done(uid)
            self.store.set_product_desc(pid, "" if text.strip() in ("/skip", "跳过") else text)
            self.store.audit(f"admin:{uid}", "set_desc", str(pid))
            self._back_to_product(chat_id, pid, "简介已更新。")
            return True
        if kind == "media":
            pid = data.get("pid")
            photos = msg.get("photo") or []
            video = msg.get("video") or {}
            if photos:
                fid, k = photos[-1]["file_id"], "photo"
            elif video.get("file_id"):
                fid, k = video["file_id"], "video"
            elif text.strip() in ("完成", "/done"):
                self._flow_done(uid)
                p = self.store.product(pid)
                if p:
                    self.send(chat_id, self._product_admin_text(p), self._product_admin_kb(p))
                return True
            else:
                self.send(chat_id, "发图片、视频，或者说「完成」结束。",
                          kb([[("完成", f"adm:mg:{pid}")]]))
                return True
            if len(self.store.media_list(pid)) >= 10:
                self._flow_done(uid)
                self.send(chat_id, "已经有 10 条了，不能再加。",
                          kb([[("商品设置", f"adm:mg:{pid}")]]))
                return True
            self.store.add_media(pid, k, fid)
            n = len(self.store.media_list(pid))
            self.send(chat_id, f"已加入第 {n} 条（{'视频' if k == 'video' else '图片'}）。"
                               "继续发，或者说「完成」。",
                      kb([[("完成", f"adm:mg:{pid}")], [("买家视角", f"adm:prev:{pid}")]]))
            return True
        if kind == "photo":
            photos = msg.get("photo") or []
            if not photos:
                if text.strip() == "/skip":
                    self.store.set_product_photo(data["pid"], "")
                    self._flow_done(uid)
                    self.send(chat_id, "已清除封面图。", kb([[("回后台", "adm:home")]]))
                    return True
                self.send(chat_id, "请发一张图片给我（或 /cancel 取消）。")
                return True
            file_id = photos[-1]["file_id"]
            self.store.set_product_photo(data["pid"], file_id)
            self.store.audit(f"admin:{uid}", "set_photo", str(data["pid"]))
            self._flow_done(uid)
            p = self.store.product(data["pid"])
            self.send(chat_id, f"封面已更新：{ui.esc(p['name'])}",
                      kb([[("买家视角", f"adm:prev:{p['id']}")],
                          [("商品设置", f"adm:mg:{p['id']}")]]))
            return True
        if kind == "emoji":
            slot = data.get("slot") or data.get("step") or ""
            eid = ""
            for ent in (msg.get("entities") or []):
                if ent.get("type") == "custom_emoji" and ent.get("custom_emoji_id"):
                    eid = str(ent["custom_emoji_id"])
            if not eid and text.strip().isdigit():
                eid = text.strip()
            import json as _json
            cur = ui.emoji_map()
            if eid:
                cur[slot] = eid
                tip = f"已设置「{ui.EMOJI_SLOTS.get(slot, slot)}」。"
            elif text.strip() == "/skip":
                cur.pop(slot, None)
                tip = f"已清除「{ui.EMOJI_SLOTS.get(slot, slot)}」。"
            else:
                self.send(chat_id, "没读到高级表情。请从表情面板里选一个带 Premium 标记的表情发给我，"
                                   "或直接发 /skip 清除。")
                return True
            self.store.set_setting("emoji", _json.dumps(cur, ensure_ascii=False))
            self.store.audit(f"admin:{uid}", "set_emoji", slot)
            self.reload_emoji()
            self._flow_done(uid)
            self.send(chat_id, tip + "\n\n" + self._emoji_text(), self._emoji_kb())
            return True
        if kind == "edit_price":
            raw = text.strip().lstrip("￥¥").strip()
            try:
                cents = pay.money_to_cents(raw)
            except (ValueError, IndexError):
                self.send(chat_id, "价格要是数字，例如 39.9 或 39.90（/cancel 取消）。")
                return True
            if cents <= 0 or cents > 99_999_900:
                self.send(chat_id, "价格需在 0.01 ~ 999999 元之间。")
                return True
            self.store.set_product_price(data["pid"], cents)
            self.store.audit(f"admin:{uid}", "set_price", f"{data['pid']}={cents}")
            self._flow_done(uid)
            p = self.store.product(data["pid"])
            self.send(chat_id, f"价格已改为 {ui.cny(cents)}：{ui.esc(p['name'])}",
                      kb([[("商品设置", f"adm:mg:{p['id']}")], [("买家视角", f"adm:prev:{p['id']}")]]))
            return True
        if kind == "edit_attrs":
            attrs = self._parse_attrs(text) if text.strip() != "/skip" else {}
            self.store.set_product_attrs(data["pid"], attrs)
            self.store.audit(f"admin:{uid}", "set_attrs", str(data["pid"]))
            self._flow_done(uid)
            p = self.store.product(data["pid"])
            block = self._attrs_block(attrs) or "（已清空）"
            self.send(chat_id, f"资料已更新：{ui.esc(p['name'])}\n\n{block}",
                      kb([[("商品设置", f"adm:mg:{p['id']}")], [("买家视角", f"adm:prev:{p['id']}")]]))
            return True
        if kind == "banner":
            photos = msg.get("photo") or []
            if photos:
                self.store.set_setting("banner", photos[-1]["file_id"])
                self.store.audit(f"admin:{uid}", "set_banner", "photo")
                msg_text = "店铺图片已更新。"
            elif text.strip() == "/skip":
                self.store.set_setting("banner", "")
                self.store.audit(f"admin:{uid}", "set_banner", "clear")
                msg_text = "店铺图片已删除，首页恢复纯文字。"
            else:
                self.send(chat_id, "请直接发图片，或发 /skip 删除。")
                return True
            self._flow_done(uid)
            self.send(chat_id, msg_text, kb([[("买家视角", "cat")], [("回后台", "adm:home")]]))
            return True
        if kind == "intro":
            intro = text.strip()
            if intro == "/skip":
                self.store.set_setting("intro", ui.default_intro(self.cfg))
            else:
                self.store.set_setting("intro", intro[:800])
            self.store.audit(f"admin:{uid}", "set_intro", str(len(intro)))
            self._flow_done(uid)
            self.send(chat_id, "店铺介绍已更新。\n\n买家看到的首页：\n\n"
                      + self.store.get_setting("intro", ui.default_intro(self.cfg)),
                      kb([[("买家视角", "cat")], [("回后台", "adm:home")]]))
            return True
        if kind == "bcast":
            self._flow_done(uid)
            self.cmd_broadcast(chat_id, uid, text)
            return True
        return False

    def _parse_attrs(self, text: str) -> dict:
        """解析商品资料：支持「字段：值」或按顺序一行一项（也可用 | 分隔）。"""
        out = {}
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        if len(lines) == 1 and ("|" in lines[0] or "｜" in lines[0]):
            lines = [x.strip() for x in lines[0].replace("｜", "|").split("|") if x.strip()]
        for i, ln in enumerate(lines):
            matched = False
            for sep in ("：", ":"):
                if sep in ln:
                    key, val = ln.split(sep, 1)
                    if key.strip() in ui.ATTR_FIELDS:
                        out[key.strip()] = val.strip()
                        matched = True
                        break
            if not matched and i < len(ui.ATTR_FIELDS):
                out[ui.ATTR_FIELDS[i]] = ln
        return out

    def _banner_hint(self) -> str:
        cur = (self.store.get_setting("banner", "") or "").strip()
        return ("当前店铺图片：<b>已设置</b>\n\n" if cur else "当前店铺图片：<b>未设置</b>\n\n") + \
            "发一张图片给我，买家打开商店时它会展现在最上方（介绍文字会变成图片说明）。\n" \
            "发 /skip 删除图片。"

    def _attrs_prompt(self, title: str = "") -> str:
        lines = [title or "商品资料", "",
                 "按顺序一行一项发我（没内容的项留空行即可）："]
        for i, f in enumerate(ui.ATTR_FIELDS, 1):
            lines.append(f"{i}. {f}")
        lines += ["", "也可以写成「版本：v1.0」这样带字段名。",
                  "不想填就发 /skip。"]
        return "\n".join(lines)

    def _attrs_block(self, attrs: dict) -> str:
        return "\n".join(f"{f}：{ui.esc(attrs[f])}" for f in ui.ATTR_FIELDS if attrs.get(f))

    def _flow_new_product(self, chat_id, uid, msg, text, step, data) -> bool:
        if step == "name":
            name = text.strip()
            if not name or len(name) > 64:
                self.send(chat_id, "名称请控制在 1-64 字之间，再发一次：")
                return True
            data["name"] = name
            self.flow[uid]["step"] = "price"
            self.send(chat_id, f"名称：<b>{ui.esc(name)}</b>\n\n"
                               "第 2 步 / 4 · 发我<b>价格</b>（单位元，例如 29.9）")
            return True
        if step == "price":
            raw = text.strip().replace("¥", "").replace("元", "")
            try:
                cents = int(round(float(raw) * 100))
                if cents <= 0 or cents > 10_000_000:
                    raise ValueError
            except ValueError:
                self.send(chat_id, "价格要写成数字，例如 <code>29.9</code>，再发一次：")
                return True
            data["price_cents"] = cents
            self.flow[uid]["step"] = "attrs"
            self.send(chat_id, f"价格：<b>{ui.cny(cents)}</b>\n\n" +
                      self._attrs_prompt("第 3 步 / 4 · 商品资料"))
            return True
        if step == "attrs":
            if text.strip() == "/skip":
                attrs = {}
            else:
                attrs = self._parse_attrs(text)
            data["attrs"] = attrs
            self.flow[uid]["step"] = "desc"
            shown = self._attrs_block(attrs) or "（未填写）"
            self.send(chat_id, f"资料已记录：\n{shown}\n\n"
                               "第 4 步 / 4 · 发我一句<b>简介</b>（可选），"
                               "不想写就发 /skip")
            return True
        if step == "desc":
            desc = "" if text.strip() == "/skip" else text.strip()
            data["desc"] = desc[:500]
            self.flow[uid]["step"] = "photo"
            self.send(chat_id, "最后一步 · 发一张<b>商品图片</b>作为封面。\n"
                               "不想放图就发 /skip，创建后也能补。")
            return True
        if step == "photo":
            photos = msg.get("photo") or []
            photo = photos[-1]["file_id"] if photos else ""
            self._flow_done(uid)
            try:
                pid = self.store.add_product(data["name"], data["price_cents"], data.get("desc", ""))
                self.store.set_product_unlimited(pid, True)   # 商品统一不限量
            except ValueError as exc:
                self.send(chat_id, f"创建失败：{exc}")
                return True
            if photo:
                self.store.set_product_photo(pid, photo)
            if data.get("attrs"):
                self.store.set_product_attrs(pid, data["attrs"])
            self.store.audit(f"admin:{uid}", "add_product", f"{pid} {data['price_cents']}")
            p = self.store.product(pid)
            block = self._attrs_block(data.get("attrs") or {})
            self.send(
                chat_id,
                "<b>商品已创建</b>\n\n"
                f"{pid}　<b>{ui.esc(p['name'])}</b>\n"
                f"价格：{ui.cny(p['price_cents'])}\n"
                + (block + "\n" if block else "")
                + f"封面：{'已设置' if photo else '未设置'}\n\n"
                "还差发货内容：传文件（一份文件无限卖）或补卡密。",
                kb([
                    [("传文件", f"adm:file:{pid}"), ("补卡密", f"adm:stock:{pid}")],
                    [("改资料", f"adm:attrs:{pid}"), ("回后台", "adm:home")],
                ]),
            )
            return True
        return False

    def _flow_stock_text(self, chat_id, uid, text, data) -> bool:
        pid = data["pid"]
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        if not lines:
            self.send(chat_id, "内容为空，发我至少一行卡密/链接（或 /cancel 取消）。")
            return True
        n = self.store.add_stock_bulk(pid, lines)
        self.store.audit(f"admin:{uid}", "add_stock", f"{pid} +{n}")
        self._flow_done(uid)
        p = self.store.product(pid)
        self.send(
            chat_id,
            f"已给「{ui.esc(p['name'])}」补充 <b>{n}</b> 条卡密。\n"
            f"当前可用 <b>{self.store.stock_count(pid)}</b> 条。",
            kb([[("商品设置", f"adm:mg:{pid}")], [("再补一批", f"adm:stock:{pid}")]]),
        )
        return True

    # ================================================================ 回调
    def admin_callback(self, cb, action: str) -> str:
        uid = (cb.get("from") or {}).get("id")
        chat_id = ((cb.get("message") or {}).get("chat") or {}).get("id")
        if not self.is_admin(uid):
            return "无权限"
        try:
            if action == "home":
                self._render(cb, self._panel_text(), self._panel_kb())
            elif action == "prod":
                text, keyboard = self._products_text()
                self._render(cb, text, keyboard)
            elif action == "orders":
                rows = self.store.recent_orders(8)
                self._render(cb, self._orders_text(rows), self._orders_kb(rows))
            elif action == "stats":
                self._render(cb, self._panel_text(), self._panel_kb())
                self.cmd_stats(chat_id, uid)
            elif action == "unlall":
                n = self.store.set_all_unlimited(True)
                self.store.audit(f"admin:{uid}", "all_unlimited", str(n))
                text, keyboard = self._products_text()
                self._render(cb, f"已把 {n} 个商品设为不限量。\n\n" + text, keyboard)
            elif action == "bcast":
                self._flow_start(chat_id, uid, "bcast", "发我要群发的公告内容（/cancel 取消）：")
                return "发公告内容给我"
            elif action == "pcast":
                rows = self.store.products(include_inactive=True)
                if not rows:
                    return "还没有商品"
                text = ("<b>群发商品</b>\n\n"
                        f"选一个商品，我把它发给全部 {self.store.active_users(3650)} 个用户。\n"
                        "每个用户会收到一张带按钮的商品卡（点进去能直接下单）。")
                self._render(cb, text, self._pcast_list_kb(rows))
            elif action.startswith("pcastgo:"):
                pid = int(action.split(":", 1)[1])
                p = self.store.product(pid)
                if not p:
                    return "商品不存在"
                n = self._broadcast_product(chat_id, uid, pid)
                return f"已开始群发（{n} 人）"
            elif action.startswith("pcast:"):
                pid = int(action.split(":", 1)[1])
                p = self.store.product(pid)
                if not p:
                    return "商品不存在"
                n = len(self.store.all_user_ids())
                media = self._pcast_items(p)
                kinds = [m["kind"] for m in media]
                media_txt = ("无（发纯文字卡）" if not media
                             else f"{len(kinds)} 条（图片 {kinds.count('photo')} · 视频 {kinds.count('video')}）")
                self._render(
                    cb,
                    f"<b>群发商品</b>\n\n"
                    f"商品　{ui.esc(p['name'])}\n"
                    f"价格　{ui.cny(p['price_cents'])}\n"
                    f"媒体　{media_txt}\n"
                    f"对象　{n} 个已验证用户\n\n"
                    "发出去后他们都会收到商品卡，可以直接点进去下单。",
                    kb([[("确认群发", f"adm:pcastgo:{pid}"), ("取消", "adm:pcast")]]),
                )
                return "确认后开始发送"
            elif action == "intro":
                cur = self.store.get_setting("intro", ui.default_intro(self.cfg))
                self._flow_start(
                    chat_id, uid, "intro",
                    "店铺介绍\n\n这段文字会显示在买家首页最上方（商品在下方按钮里）。\n"
                    "支持简单排版：<b>粗体</b> / <i>斜体</i>。\n\n"
                    "当前内容：\n" + cur + "\n\n发我新的介绍，或 /skip 恢复默认。",
                )
                return "发我店铺介绍"
            elif action == "banner":
                self._flow_start(chat_id, uid, "banner", self._banner_hint())
                return "发我店铺图片"
            elif action == "new":
                self._flow_start(
                    chat_id, uid, "new_product",
                    "<b>新增商品</b>　第 1 步 / 4\n\n先发我<b>商品名称</b>"
                    "（例如：自动化脚本源码）。\n随时发 /cancel 取消。",
                    step="name",
                )
                return "请发商品名称"
            elif action == "emo":
                self._render(cb, self._emoji_text(), self._emoji_kb())
            elif action == "emoclr":
                self.store.set_setting("emoji", "{}")
                self.reload_emoji()
                self.store.audit(f"admin:{uid}", "emoji_clear", "")
                self._render(cb, "高级表情已全部清除。\n\n" + self._emoji_text(), self._emoji_kb())
            elif action.startswith("emopick:"):
                slot = action.split(":", 1)[1]
                label = ui.EMOJI_SLOTS.get(slot, slot)
                self._flow_start(
                    chat_id, uid, "emoji",
                    f"<b>设置「{label}」的高级表情</b>\n\n"
                    "在 Telegram 里挑一个高级表情发给我（就是输入框表情面板里带 Premium 标记的那些）。\n"
                    "发 /skip 可以清除这一项。",
                    slot=slot,
                )
                return f"请发一个高级表情给「{label}」"
            elif action.startswith("del:"):
                pid = int(action[4:])
                p = self.store.product(pid)
                if not p:
                    return "商品不存在"
                self._render(
                    cb,
                    f"<b>删除商品</b>\n\n"
                    f"{pid}　<b>{ui.esc(p['name'])}</b>\n\n"
                    "商品会被彻底删除，连同它还没卖出去的库存。\n"
                    "已成交的订单和发货记录会保留，买家仍能查单。\n\n"
                    "确定删除吗？",
                    kb([[("确认删除", f"adm:delyes:{pid}")],
                        [("不删了", f"adm:mg:{pid}")]]),
                )
            elif action.startswith("delyes:"):
                pid = int(action[7:])
                ok = self.store.delete_product(pid)
                self.store.audit(f"admin:{uid}", "delete_product", str(pid))
                text, keyboard = self._products_text()
                self._render(cb, ("已删除商品 " + str(pid) + "。\n\n" if ok else "商品已不存在。\n\n") + text,
                             keyboard)
            elif action.startswith("price:"):
                pid = int(action[6:])
                p = self.store.product(pid)
                if not p:
                    return "商品不存在"
                self._flow_start(
                    chat_id, uid, "edit_price",
                    f"改「{ui.esc(p['name'])}」的价格\n\n"
                    f"当前　{ui.cny(p['price_cents'])}\n\n"
                    "发我新价格（元，例如 39.9），/cancel 取消。",
                    pid=pid,
                )
                return "发我新价格"
            elif action.startswith("attrs:"):
                pid = int(action[6:])
                p = self.store.product(pid)
                if not p:
                    return "商品不存在"
                cur = self.store.product_attrs(pid)
                cur_txt = "\n".join(cur.get(f, "") for f in ui.ATTR_FIELDS)
                self._flow_start(
                    chat_id, uid, "edit_attrs",
                    f"改「{ui.esc(p['name'])}」的商品资料\n\n" +
                    self._attrs_prompt("") +
                    "\n当前内容（按顺序）：\n<code>" + ui.esc(cur_txt or "（空）") + "</code>",
                    pid=pid,
                )
                return "发我新的资料"
            elif action.startswith("repl:"):
                pid = int(action[5:])
                p = self.store.product(pid)
                if not p:
                    return "商品不存在"
                self._flow_start(
                    chat_id, uid, "replace_file",
                    f"更换「{ui.esc(p['name'])}」的源码包\n\n"
                    "把<b>新的文件</b>发给机器人，我会立刻替换掉当前发货用的那份。\n"
                    "也可以直接发一段卡密/下载链接来替换。\n\n"
                    "已买过的买家历史记录不受影响；/cancel 取消。",
                    pid=pid,
                )
                return "把新源码包文件发给我"
            elif action.startswith("dump:"):
                pid = int(action[5:])
                p = self.store.product(pid)
                if not p:
                    return "商品不存在"
                items = self.store.available_stock(pid, 10)
                if not items:
                    return "这个商品没有可提取的内容"
                ok = 0
                for it in items:
                    try:
                        if it["kind"] == "file":
                            self.api.send_document(chat_id, it["content"],
                                                   caption=ui.esc(it["file_name"] or ""))
                        else:
                            self.send(chat_id, f"<code>{ui.esc(it['content'])}</code>")
                        ok += 1
                    except TgError as exc:
                        log.warning("提取内容失败 stock=%s: %s", it["id"], exc)
                self.store.audit(f"admin:{uid}", "extract_stock", f"{pid} {ok}")
                self.send(chat_id, f"已提取 {ok} 条（共 {len(items)} 条）。",
                          kb([[("商品设置", f"adm:mg:{pid}")]]))
                return "已发给你"
            elif action.startswith("name:"):
                pid = int(action[5:])
                p = self.store.product(pid)
                if not p:
                    return "商品不存在"
                self._flow_start(chat_id, uid, "edit_name",
                                 f"当前名称：{ui.esc(p['name'])}\n\n发我新名称（/cancel 取消）。",
                                 pid=pid)
                return "发我新名称"
            elif action.startswith("desc:"):
                pid = int(action[5:])
                p = self.store.product(pid)
                if not p:
                    return "商品不存在"
                self._flow_start(
                    chat_id, uid, "edit_desc",
                    f"当前简介：\n{ui.esc(p['description'] or '（空）')}\n\n"
                    "发我新简介，或 /skip 清空（/cancel 取消）。",
                    pid=pid,
                )
                return "发我新简介"
            elif action.startswith("mg:"):
                # 从「完成」按钮进来时顺手结束媒体向导，否则下一条文字会被向导吃掉
                self.flow.pop(uid, None)
                self._show_product_admin(cb, int(action[3:]))
            elif action.startswith("prev:"):
                pid = int(action[5:])
                p = self.store.product(pid)
                if not p:
                    return "商品不存在"
                text, keyboard = ui.product_card(
                    self.cfg, p, self.store.stock_count(pid), self.store.sold_count(pid)
                )
                if (p["photo"] or "").strip():
                    self._render_media(cb, p["photo"], text, keyboard)
                else:
                    self._render(cb, text, keyboard)
            elif action.startswith("stock:"):
                pid = int(action[6:])
                p = self.store.product(pid)
                if not p:
                    return "商品不存在"
                self._flow_start(
                    chat_id, uid, "stock_text",
                    f"给「{ui.esc(p['name'])}」补卡密\n\n"
                    "把卡密/下载链接<b>一条一行</b>发给我，一次可发多条。\n"
                    "（/cancel 取消）",
                    pid=pid,
                )
                return "发卡密给我"
            elif action.startswith("file:"):
                pid = int(action[5:])
                p = self.store.product(pid)
                if not p:
                    return "商品不存在"
                self._flow_start(
                    chat_id, uid, "stock_file",
                    f"给「{ui.esc(p['name'])}」传发货文件\n\n"
                    "直接把文件发给机器人即可，买家付款后收到这个文件。\n"
                    "文件存在 Telegram，不占服务器空间；上限 50MB。\n"
                    "（/cancel 取消）",
                    pid=pid,
                )
                return "把文件发给我"
            elif action.startswith("photo:"):
                pid = int(action[6:])
                p = self.store.product(pid)
                if not p:
                    return "商品不存在"
                self._flow_start(
                    chat_id, uid, "photo",
                    f"给「{ui.esc(p['name'])}」设封面\n\n"
                    "发一张图片给我（建议 1:1 或 4:3，宽度 800px 以上）。\n"
                    "发 /skip 可清除封面。（/cancel 取消）",
                    pid=pid,
                )
                return "把图片发给我"
            elif action.startswith("media:"):
                pid = int(action[6:])
                p = self.store.product(pid)
                if not p:
                    return "商品不存在"
                if len(self.store.media_list(pid)) >= 10:
                    return "最多 10 条媒体，先清空"
                self._flow_start(
                    chat_id, uid, "media", pid=pid,
                    prompt=("把图片或视频一条条发给我，发几条都行，发完点「完成」。\n"
                            "相册里的图片不能带按钮，买家看到的是图片 + 下面的商品卡片。"),
                )
                return "一条条发给我"
            elif action.startswith("mediaclr:"):
                pid = int(action[12:])
                n = self.store.clear_media(pid)
                self.store.audit(f"admin:{uid}", "clear_media", f"{pid}:{n}")
                self._show_product_admin(cb, pid)
                return f"已清空 {n} 条"
            elif action.startswith("unl:"):
                pid = int(action[4:])
                p = self.store.product(pid)
                if not p:
                    return "商品不存在"
                on = not bool(p["unlimited"])
                self.store.set_product_unlimited(pid, on)
                self.store.audit(f"admin:{uid}", "set_unlimited", f"{pid} {int(on)}")
                self._show_product_admin(cb, pid)
                return "不限量已开启" if on else "不限量已关闭"
            elif action.startswith("toggle:"):
                pid = int(action[7:])
                p = self.store.product(pid)
                if p:
                    self.store.set_product_active(pid, not bool(p["active"]))
                self._show_product_admin(cb, pid)
                return "已切换上架状态"
            elif action.startswith("o:"):
                o = self.store.order(action[2:])
                if not o:
                    return "订单不存在"
                self._render(cb, self._order_text(o), self._order_kb(o))
            elif action.startswith("pay:"):
                return self._admin_confirm(action[4:])
            elif action.startswith("resend:"):
                o = self.store.order(action[7:])
                if not o:
                    return "订单不存在"
                if o["status"] in ("paid", "paid_no_stock", "expired", "pending"):
                    self.store.conn().execute(
                        "UPDATE orders SET status='paid' WHERE id=? AND status IN "
                        "('paid_no_stock','expired','pending')", (o["id"],)
                    )
                    o = self.store.order(o["no"])
                    self.deliver_order(o)
                else:
                    self.resend_delivery(o)
                return "已处理"
            elif action == "visitors" or action.startswith("visitors:"):
                try:
                    page = max(0, int(action.split(":")[1])) if ":" in action else 0
                except ValueError:
                    page = 0
                rows, total = self.store.blocked_page(page * self.PAGE_BLOCKED, self.PAGE_BLOCKED)
                if not rows and page > 0:
                    page = 0
                    rows, total = self.store.blocked_page(0, self.PAGE_BLOCKED)
                self._render(cb, self._visitors_text(rows, page, total),
                             self._visitors_kb(page, total))
            elif action == "users" or action.startswith("users:"):
                page = self._users_page_no(action)
                rows, total = self.store.users_page(page * self.PAGE_USERS, self.PAGE_USERS)
                if not rows and page > 0:
                    page = 0
                    rows, total = self.store.users_page(0, self.PAGE_USERS)
                self._render(cb, self._users_text(rows, page, total),
                             self._users_kb(page, total))
            elif action.startswith("delorder:"):
                o = self.store.order(action[9:])
                if not o:
                    return "订单不存在"
                self._render(
                    cb,
                    f"<b>删除订单</b>\n\n订单　<code>{o['no']}</code>\n"
                    f"商品　{ui.esc(o['product_name'])}\n"
                    f"金额　{ui.cny(o['amount_cents'])}\n\n"
                    "删除后这条订单和它的发货记录都会消失，买家的「我的订单」里也看不到，"
                    "解锁的库存会回到可售。确定删除吗？",
                    kb([[("确定删除", f"adm:delyesorder:{o['no']}")],
                        [("取消", f"adm:o:{o['no']}")]]),
                )
            elif action.startswith("delyesorder:"):
                o = self.store.order(action[12:])
                if not o:
                    return "订单不存在"
                ok = self.store.delete_order(o["id"])
                self._render(
                    cb,
                    f"订单 <code>{ui.esc(action[12:])}</code> 已删除。" if ok else "删除失败。",
                    kb([[("返回订单列表", "adm:orders")], [("返回后台", "adm:home")]]),
                )
                return "已删除" if ok else "删除失败"
            elif action.startswith("cancel:"):
                o = self.store.order(action[7:])
                if not o:
                    return "订单不存在"
                self.store.cancel_order(o["id"])
                o = self.store.order(o["no"])
                self._render(cb, self._order_text(o), self._order_kb(o))
                return "已取消"
        except (ValueError, IndexError):
            return "操作已失效"
        return "已处理"

    def _admin_confirm(self, no: str) -> str:
        order, result = self.store.mark_paid(no, pay_ref="manual")
        if result == "not_found":
            return "订单不存在"
        if result == "already":
            return "该订单已支付"
        if result != "ok":
            return f"无法确认：{result}"
        self.store.audit("admin", "manual_paid", no)
        self.deliver_order(order)
        return "已确认并发货"
