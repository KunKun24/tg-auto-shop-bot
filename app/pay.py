# telegram BOT开发认准 @sad1881
"""支付通道：易支付（支付宝/微信）+ USDT-TRC20 链上收款。

易支付协议（国内绝大多数聚合网关、包括不少「免签」网关都兼容）：
  下单: GET {gateway}/submit.php?pid=&type=&out_trade_no=&notify_url=&return_url=&name=&money=&sitename=&sign=&sign_type=MD5
  签名: 参数按 key 升序拼成 a=b&c=d，末尾直接拼商户密钥，MD5 小写
  回调: POST 表单，含 trade_no/out_trade_no/type/money/trade_status=TRADE_SUCCESS/sign，
        验签通过后回纯文本 "success"
"""
from __future__ import annotations

import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request

TRC20_USDT = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"


# --------------------------------------------------------------------- 易支付
def epay_sign(params: dict, key: str) -> str:
    items = []
    for k, v in params.items():
        if k in ("sign", "sign_type") or v is None or v == "":
            continue
        items.append((k, str(v)))
    items.sort(key=lambda kv: kv[0])
    raw = "&".join(f"{k}={v}" for k, v in items) + key
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def epay_pay_url(cfg, order) -> str:
    params = {
        "pid": cfg.epay_pid,
        "type": cfg.epay_alipay_type if order["pay_method"] == "alipay" else cfg.epay_wxpay_type,
        "out_trade_no": order["no"],
        "notify_url": cfg.notify_url(),
        "return_url": cfg.return_url(),
        "name": order["product_name"],
        "money": f"{int(order['amount_cents']) / 100:.2f}",
        "sitename": cfg.epay_sitename or cfg.shop_name,
    }
    params["sign"] = epay_sign(params, cfg.epay_key)
    params["sign_type"] = "MD5"
    base = cfg.epay_gateway.rstrip("/")
    return f"{base}/submit.php?" + urllib.parse.urlencode(params)


def epay_mapi(cfg, order, client_ip: str = "") -> tuple[dict | None, str]:
    """mapi.php 下单，返回 ({"payurl","trade_no"}, "ok") 或 (None, 原因)。

    用 mapi 而不是 submit.php 的原因：mapi 返回 JSON 里的 payurl，
    可以在服务器侧生成二维码发给买家，不必让买家在浏览器里跳转。
    """
    method = "alipay" if order["pay_method"] == "alipay" else "wxpay"
    params = {
        "pid": cfg.epay_pid,
        "type": cfg.epay_alipay_type if method == "alipay" else cfg.epay_wxpay_type,
        "out_trade_no": order["no"],
        "notify_url": cfg.notify_url(),
        "return_url": cfg.return_url(),
        "name": order["product_name"],
        "money": f"{int(order['amount_cents']) / 100:.2f}",
        "clientip": client_ip or "127.0.0.1",
        "device": "pc",
        "sitename": cfg.epay_sitename or cfg.shop_name,
    }
    params["sign"] = epay_sign(params, cfg.epay_key)
    params["sign_type"] = "MD5"
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(f"{cfg.epay_gateway.rstrip('/')}/mapi.php", data=data,
                                 headers={"User-Agent": "shopbot/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = resp.read().decode("utf-8", "ignore")
    except Exception as exc:  # 网络/HTTP 错误都退回页面跳转
        return None, f"mapi 请求失败: {exc}"
    try:
        obj = json.loads(body or "{}")
    except json.JSONDecodeError:
        return None, "mapi 返回的不是 JSON"
    if str(obj.get("code")) not in ("1", "200"):
        return None, str(obj.get("msg") or obj.get("message") or "mapi 返回 code!=1")
    # 有的易支付站会直接回原生扫码串（weixin://… / https://qr.alipay.com/…），
    # 字段名各家不同，全部认；拿到原生码时优先用它，扫码就不用再跳网页。
    native = ""
    for key in ("qrcode", "qr_code", "qrcode_url", "code_url", "native", "url"):
        val = str(obj.get(key) or "").strip()
        if val.startswith(("weixin://", "wxp://", "alipays://", "https://qr.alipay.com")):
            native = val
            break
    payurl = native or str(obj.get("payurl") or obj.get("qrcode") or "").strip()
    if not payurl:
        return None, "mapi 没有返回支付地址"
    return {"payurl": payurl, "native": bool(native),
            "trade_no": str(obj.get("trade_no") or "")}, "ok"


def epay_verify(cfg, form: dict) -> tuple[bool, str]:
    """返回 (是否有效, 原因)。按协议完整校验签名 + 状态。"""
    if not form:
        return False, "empty"
    if str(form.get("sign", "")).lower() != epay_sign(form, cfg.epay_key).lower():
        return False, "bad_sign"
    if str(form.get("pid", cfg.epay_pid)) != str(cfg.epay_pid):
        return False, "bad_pid"
    if str(form.get("trade_status", "TRADE_SUCCESS")) not in ("TRADE_SUCCESS", "SUCCESS"):
        return False, "not_success"
    return True, "ok"


def money_to_cents(text: str, scale: int = 100) -> int:
    """'12.30' -> 1230；容错浮点误差。"""
    s = str(text).strip()
    neg = s.startswith("-")
    s = s.lstrip("+-")
    whole, _, frac = s.partition(".")
    frac = (frac + "0" * 2)[:2] if scale == 100 else (frac + "0" * 6)[:6]
    val = int(whole or "0") * scale + int(frac or "0")
    return -val if neg else val


# --------------------------------------------------------------------- USDT
def usdt_unit_micro(price_cents: int, cny_per_usdt: float) -> int:
    """人民币价格 -> USDT 单价（微），保留 2 位小数。"""
    if cny_per_usdt <= 0:
        raise ValueError("CNY_PER_USDT 必须大于 0")
    usdt = price_cents / 100.0 / cny_per_usdt
    return int(round(usdt * 100)) * 10_000


def micro_to_str(micro: int, decimals: int = 2) -> str:
    return f"{micro / 1_000_000:.{decimals}f}"


class TronGrid:
    """拉取某个 TRC20 地址的收款记录。文档：https://developers.tron.network/"""

    def __init__(self, base: str = "https://api.trongrid.io", api_key: str = ""):
        self.base = base.rstrip("/")
        self.api_key = api_key

    def incoming_usdt(self, address: str, since_ms: int, limit: int = 100) -> list[dict]:
        query = urllib.parse.urlencode({
            "only_to": "true",
            "limit": limit,
            "min_timestamp": int(since_ms),
            "contract_address": TRC20_USDT,
        })
        url = f"{self.base}/v1/accounts/{address}/transactions/trc20?{query}"
        req = urllib.request.Request(url)
        if self.api_key:
            req.add_header("TRON-PRO-API-KEY", self.api_key)
        req.add_header("Accept", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                body = json.loads(resp.read().decode("utf-8") or "{}")
        except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"TronGrid 请求失败: {exc}") from None
        out = []
        for item in body.get("data") or []:
            token = (item.get("token_info") or {}).get("address") or ""
            if token and token != TRC20_USDT:
                continue
            try:
                value = int(item.get("value") or 0)
            except (TypeError, ValueError):
                continue
            out.append({
                "txid": item.get("transaction_id") or "",
                "from": item.get("from") or "",
                "to": item.get("to") or "",
                "micro": value,
                "ts_ms": int(item.get("block_timestamp") or 0),
            })
        return out


def match_usdt_payment(transfers: list[dict], orders: list[dict], address: str,
                       used_txids: set[str]) -> tuple[dict | None, dict | None]:
    """在转账列表里找与待支付订单金额完全相等的收款。

    返回 (order, transfer)；未命中返回 (None, None)。
    """
    by_amount: dict[int, list[dict]] = {}
    for o in orders:
        if o.get("amount_micro"):
            by_amount.setdefault(int(o["amount_micro"]), []).append(o)
    if not by_amount:
        return None, None
    for tx in sorted(transfers, key=lambda t: t.get("ts_ms", 0)):
        if tx.get("to") != address:
            continue
        if tx.get("txid") in used_txids:
            continue
        candidates = by_amount.get(int(tx.get("micro") or 0))
        if not candidates:
            continue
        # 金额唯一（带 1~99 分的唯一标记），取最早创建的一单
        order = sorted(candidates, key=lambda o: o.get("created_at", 0))[0]
        return order, tx
    return None, None
