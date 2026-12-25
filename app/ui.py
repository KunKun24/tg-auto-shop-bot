# telegram BOT开发认准 @sad1881
"""界面文案与键盘（买家侧）。纯文字排版，不用 emoji。"""
from __future__ import annotations

import time

from .tg import kb

STATUS_NAMES = {
    "pending": "待支付",
    "paid": "已支付",
    "delivered": "已发货",
    "expired": "已过期",
    "cancelled": "已取消",
    "paid_no_stock": "已付款·缺货",
}

METHOD_NAMES = {"alipay": "支付宝", "wxpay": "微信支付", "usdt": "USDT-TRC20"}

# 商品资料固定字段（顺序即录入顺序）
ATTR_FIELDS = ["版本", "语言", "运行环境", "交付方式", "有效期"]

DIV = "┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄"

def default_intro(cfg=None) -> str:
    name = (getattr(cfg, "shop_name", "") or "自助发卡商店").strip()
    return _intro_tpl(name)


INTRO_TPL = (
    "<b>✨ 欢迎来到 {name} ✨</b>\n\n"
    "🛒 自动发卡 · 支付成功后立即发货\n"
    "📦 所有商品均为数字内容，请先阅读商品说明再下单\n"
    "🧾 输入 /orders 查看订单，输入 /help 查看帮助"
)

DEFAULT_INTRO = INTRO_TPL.replace("{name}", "自助发卡商店")


def _intro_tpl(name: str) -> str:
    """店铺名只在标题行替换，其余是固定文案。"""
    return INTRO_TPL.replace("{name}", name)


BLUE = "primary"   # Telegram 按钮蓝色底（Bot API 9.4+）

# ---------------------------------------------------------------- 高级表情
# 槽位 -> custom_emoji_id；由后台设置，未设置时用普通 emoji 兜底。
EMOJI_SLOTS = {
    "shop": "商店标题",
    "pay": "支付成功",
    "deliver": "发货",
    "alert": "提醒",
    "order": "订单",
}
_EMOJI_IDS: dict[str, str] = {}


def set_emoji_map(mapping: dict) -> None:
    global _EMOJI_IDS
    _EMOJI_IDS = {k: str(v) for k, v in (mapping or {}).items() if str(v).strip()}


def emoji_map() -> dict:
    return dict(_EMOJI_IDS)


def em(text: str, slot: str) -> str:
    """把普通 emoji 换成高级表情（后台配置过该槽位时）。"""
    eid = _EMOJI_IDS.get(slot)
    if not eid or not text:
        return text
    return f'<tg-emoji emoji-id="{eid}">{text}</tg-emoji>'



# ---------------------------------------------------------------- 格式助手
def esc(s) -> str:
    return (str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def cny(cents: int) -> str:
    return f"￥{int(cents) / 100:.2f}"


def usdt(micro: int) -> str:
    return f"{int(micro) / 1_000_000:.2f} USDT"


def ts(epoch: int) -> str:
    return time.strftime("%m-%d %H:%M", time.localtime(int(epoch)))


def stock_text(p, stock: int) -> str:
    if p["unlimited"]:
        return "不限量"
    return f"{stock} 份" if stock > 0 else "已售罄"


def blue(text: str, data: str) -> dict:
    return {"text": text, "callback_data": data, "style": BLUE}


# ---------------------------------------------------------------- 排版约定
# 标题、关键值  -> <b>       （唯一的"层级"，Telegram 没有字号）
# 说明、时间、次要信息 -> <i>
# 卡密、订单号、地址、链接 -> <code>（可点按复制）
# 多条卡密、规格表 -> <pre>（等宽对齐，一次复制整块）
# 店铺介绍、注意事项 -> <blockquote>（左侧竖线，天然分区）
# <u> 视觉上像链接，冲突，只在"需要点按"的文字上用
# <s> 只用于失效信息：过期/取消订单的时间

MAU_MIN = 10   # 月活低于这个数就不显示，免得看着像没人来


def _quote(text: str) -> str:
    return f"<blockquote>{text}</blockquote>"


def bot_url(cfg) -> str:
    username = (getattr(cfg, "bot_username", "") or "").lstrip("@")
    return f"https://t.me/{username}" if username else ""


def footer_line(cfg) -> str:
    name = (getattr(cfg, "shop_name", "") or "自助发卡商店").strip()
    username = (getattr(cfg, "bot_username", "") or "").lstrip("@")
    return f"✦ {name} ✦" + (f" @{username}" if username else "")


def footer(cfg) -> str:
    return "\n".join([footer_line(cfg)] * 3)


def contact_link(cfg) -> str:
    raw = (getattr(cfg, "support_contact", "") or "").strip()
    if not raw:
        return "请联系管理员"
    if raw.startswith("@"):
        return f'<a href="https://t.me/{raw[1:]}"><b>点击联系客服</b></a>'
    if raw.startswith(("http://", "https://")):
        return f'<a href="{esc(raw)}"><b>点击联系客服</b></a>'
    return esc(raw)


def button_label(idx: int, p, attrs: dict | None = None) -> str:
    """统一按钮文案：编号-商品名称-点击看UI-￥价格。"""
    return f"编号{idx}-{esc(p['name'])}-点击看UI-{cny(p['price_cents'])}"


def product_list(cfg, intro: str, products, stock_count, mau: int = 0,
                 attrs_of=None) -> tuple[str, dict]:
    """首页：介绍放在引用块里，商品全部下沉到按钮。"""
    intro = (intro or DEFAULT_INTRO).strip()
    text = intro if "<blockquote>" in intro else _quote(intro)
    if not products:
        text += "\n\n<i>暂无在售商品，稍后再来看看。</i>"
        return text, kb([[("我的订单", "my"), ("帮助", "help")]])

    # 这一行直接复刻按钮上的文字，一次一个商品
    link = bot_url(cfg)
    listing = "\n".join(
        (f'<a href="{link}">{button_label(idx, p)}</a>' if link else button_label(idx, p))
        for idx, p in enumerate(products, 1)
    )
    text += f"\n\n{listing}"
    text += f"\n\n{DIV}\n<b>在售商品</b>　{len(products)} 件"
    if mau >= MAU_MIN:
        text += f"\n<i>近 30 天 {mau} 人光顾</i>"

    rows = []
    for idx, p in enumerate(products, 1):
        n = stock_count(p["id"])
        sold_out = not (p["unlimited"] or n > 0)
        tail = "（售罄）" if sold_out else ""
        attrs = attrs_of(p["id"]) if attrs_of else {}
        rows.append([blue(button_label(idx, p, attrs) + tail, f"p:{p['id']}")])
    text += f"\n\n{footer(cfg)}"
    rows.append([("我的订单", "my"), ("帮助", "help")])
    return text, kb(rows)


# 机器人贴的表情（改这里就能换）：买家发来的消息、机器人自己发的消息
REACT_INCOMING = "👍"
REACT_OUTGOING = "👍"


# ---------------------------------------------------------------- 商品详情
def spec_block(attrs: dict | None) -> str:
    """商品属性排成等宽对齐块：标签补足 5 个全角宽，值跟随。"""
    attrs = attrs or {}
    rows = []
    for field in ATTR_FIELDS:
        val = (attrs.get(field) or "").strip()
        if val:
            rows.append(f"{field}：" + "　" * max(0, 5 - len(field)) + val)
    if not rows:
        return ""
    # 不用 <pre>：等宽块里无法加粗。中文与全角空格在任何字体里都是全角宽，
    # 所以用全角空格补位照样对齐，同时每行可以整行加粗。
    body = "\n".join(f"<b>{line}</b>" for line in rows)
    return f"<blockquote>{body}</blockquote>"


def product_card(cfg, p, stock: int, sold: int = 0, attrs: dict | None = None) -> tuple[str, dict]:
    lines = [f"<b>{esc(p['name'])}</b>"]
    if p["description"]:
        lines.append(f"<b>{esc(p['description'])}</b>")

    lines.append("")
    lines.append(f"价格：<b>{cny(p['price_cents'])}</b>")
    lines.append(f"联系客服　{contact_link(cfg)}")

    spec = spec_block(attrs)
    if spec:
        lines += ["", spec]

    lines += ["", "<b>支付成功后自动发货</b>", "", footer(cfg)]
    rows = []
    if p["unlimited"] or stock > 0:
        rows.append([blue(f"立即购买　{cny(p['price_cents'])}", f"buy:{p['id']}")])
    else:
        rows.append([("已售罄", "cat")])
    rows.append([("返回商品列表", "cat")])
    return "\n".join(lines), kb(rows)


# ---------------------------------------------------------------- 收银台
def _order_box(order) -> str:
    return (
        f"商品　{esc(order['product_name'])}\n"
        f"金额　<b>{cny(order['amount_cents'])}</b>\n"
        f"订单：<code>{order['no']}</code>"
    )


def order_header(order) -> str:
    return (
        f"订单号　<code>{order['no']}</code>\n"
        f"商品　{esc(order['product_name'])} × {order['qty']}\n"
        f"金额　<b>{cny(order['amount_cents'])}</b>\n"
        f"状态：<b>{STATUS_NAMES.get(order['status'], order['status'])}</b>\n"
        f"创建：<i>{ts(order['created_at'])}</i>"
    )


def _left(order) -> str:
    left = max(0, int(order["expires_at"]) - int(time.time()))
    return f"{left // 60}:{left % 60:02d}"


def choose_pay_text(p, qty: int, cfg) -> str:
    total = int(p["price_cents"]) * qty
    return (
        "<b>确认订单</b>\n\n"
        f"商品　{esc(p['name'])}\n"
        f"{DIV}\n"
        f"合计　<b>{cny(total)}</b>\n\n"
        "<i>选一种支付方式，付款后自动发货</i>"
    )


def qr_pay_text(order, cfg) -> str:
    method = METHOD_NAMES.get(order["pay_method"], order["pay_method"])
    return (
        "<b>扫码支付</b>\n\n"
        f"{_order_box(order)}\n"
        f"{DIV}\n"
        f"支付　<b>{method}</b>\n"
        f"剩余　<b>{_left(order)}</b>\n\n"
        + _quote(f"打开{method}扫一扫，或长按图片识别二维码付款。\n"
                 "图片看不清就点「在浏览器打开」，效果一样。\n"
                 "付款成功后机器人自动发货，不必回来确认。")
    )


def qr_buttons(payurl: str, no: str = "") -> dict:
    rows = [[{"text": "在浏览器打开", "url": payurl}]]
    if no:
        rows.append([blue("取消订单", f"cancel:{no}")])
    return kb(rows)


def pay_buttons(cfg, pid: int, qty: int) -> dict:
    rows = [[blue(METHOD_NAMES.get(m, m), f"pm:{pid}:{qty}:{m}")] for m in cfg.pay_methods()]
    rows.append([("返回商品", f"p:{pid}")])
    return kb(rows)


def epay_pay_text(order, pay_url: str, cfg) -> tuple[str, dict]:
    method = METHOD_NAMES.get(order["pay_method"], order["pay_method"])
    text = (
        "<b>订单已创建</b>\n\n"
        f"{_order_box(order)}\n"
        f"{DIV}\n"
        f"支付　<b>{method}</b>\n"
        f"剩余　<b>{_left(order)}</b>\n\n"
        + _quote("点下方按钮跳转收银台。付款成功后机器人自动发货，不需要回来确认。")
    )
    rows = [
        [{"text": f"去支付　{cny(order['amount_cents'])}", "url": pay_url}],
        [("我已完成支付", f"chk:{order['no']}"), ("取消订单", f"cancel:{order['no']}")],
        [("我的订单", "my")],
    ]
    return text, kb(rows)


def usdt_pay_text(order, cfg) -> tuple[str, dict]:
    amount = usdt(order["amount_micro"])
    text = (
        "<b>USDT 订单已创建</b>\n\n"
        f"{_order_box(order)}\n"
        f"应付　<b>{amount}</b>\n"
        f"{DIV}\n"
        "收款地址：<i>TRC20</i>\n"
        f"<code>{esc(cfg.usdt_address)}</code>\n\n"
        f"<b>请精确转账 {amount}</b>\n"
        "<i>金额带唯一尾数用于自动核对，多转少转都不会自动发货。</i>\n"
        "<i>只支持 TRC20 网络，选错链资产无法找回。</i>\n\n"
        f"剩余　<b>{_left(order)}</b>\n"
        "<i>到账后 30 秒内自动发货</i>"
    )
    rows = [
        [{"text": "复制收款地址", "copy_text": {"text": cfg.usdt_address}}],
        [("检查到账", f"chk:{order['no']}"), ("取消订单", f"cancel:{order['no']}")],
        [("我的订单", "my")],
    ]
    return text, kb(rows)


# ---------------------------------------------------------------- 发货
def delivery_text(order, items: list[dict]) -> str:
    head = (
        "<b>付款成功，已自动发货</b>\n\n"
        f"商品　{esc(order['product_name'])}\n"
        f"金额　<b>{cny(order['amount_cents'])}</b>\n"
        f"订单：<code>{order['no']}</code>"
    )
    if not items:
        return head
    texts = [it for it in items if it["kind"] == "text"]
    files = [it for it in items if it["kind"] == "file"]
    parts = [head, "", DIV, ""]
    if texts:
        if len(texts) == 1:
            parts.append(f"<b>你的卡密 / 下载链接</b>\n<code>{esc(texts[0]['content'])}</code>")
        else:
            block = "\n".join(esc(it["content"]) for it in texts)
            parts.append(f"<b>你的卡密 / 下载链接</b>　{len(texts)} 条\n<pre>{block}</pre>")
    if files:
        parts.append(f"<i>{len(files)} 个文件已单独发送，请查看上方消息。</i>")
    parts.append("")
    parts.append(_quote("请及时保存，订单可在「我的订单」里重新查看。"))
    return "\n".join(parts)


VERIFY_TEXT = (
    "<b>人机验证</b>\n\n"
    "为防止机器人被刷量，第一次使用需要先验证一下。\n"
    "请点击下面 <b>正确的数字</b>："
)


def verify_text(answer: int) -> str:
    return VERIFY_TEXT + f"\n\n<blockquote><b>{answer}</b></blockquote>"


def verify_kb(options, token: str) -> dict:
    return kb([[blue(str(v), f"vf:{token}:{v}") for v in options]])


def my_orders_text(orders) -> tuple[str, dict]:
    if not orders:
        return "<i>你还没有订单。</i>", kb([[("去逛逛", "cat")]])
    lines = ["<b>我的订单</b>", ""]
    for o in orders:
        status = STATUS_NAMES.get(o["status"], o["status"])
        when = ts(o["created_at"])
        if o["status"] in ("expired", "cancelled"):
            when = f"<s>{when}</s>"
        else:
            when = f"<i>{when}</i>"
        lines.append(
            f"<b>{status}</b>　<code>{o['no']}</code>\n"
            f"　{esc(o['product_name'])}　{cny(o['amount_cents'])}\n"
            f"　{when}"
        )
        lines.append("")
    rows = []
    for o in orders:
        if o["status"] == "delivered":
            rows.append([(f"重新发送 {o['no']}", f"od:{o['no']}")])
    rows.append([("返回商店", "cat")])
    return "\n".join(lines).rstrip(), kb(rows)


HELP_TEXT = (
    "<b>购买帮助</b>\n\n"
    "<b>怎么买</b>\n"
    "1　点下方「进店选购」，挑一个商品\n"
    "2　详情页点「立即购买」\n"
    "3　选支付宝或微信，扫码付款\n"
    "4　付完自动发货，源码 zip 直接发到聊天里\n\n"
    "<b>付了钱没收到货</b>\n"
    "· 点「我的订单」，找到那一笔，点「我已完成支付」\n"
    "· 仍没反应就点商品页的「-点击联系」，把订单号发给作者\n\n"
    "<b>要知道的事</b>\n"
    "· 订单 30 分钟不付会自动关闭，库存会放回货架\n"
    "· 每个商品一单一份，重复购买请重新下单\n"
    "· 二维码扫不出来就点「在浏览器打开」，效果一样\n"
    "· 源码是虚拟商品，发货后不支持无理由退款\n\n"
    + _quote("查订单 /orders　回首页 /start")
)


# ---------------------------------------------------------------- 多语言（买家侧）
# 做法：中文是唯一「真身」，英文用逐句替换的映射表叠上去。
# 商品名、店铺介绍、买家昵称这些管理员/用户自己填的内容保持原样，不翻译。
