# telegram BOT开发认准 @sad1881
"""配置加载：优先环境变量，其次 .env 文件。无第三方依赖。"""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _read_env_file(path: str) -> dict[str, str]:
    data: dict[str, str] = {}
    if path and os.path.exists(path):
        with open(path, encoding="utf-8-sig") as fh:
            for raw in fh:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                val = val.strip()
                if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
                    val = val[1:-1]
                data[key.strip()] = val
    return data


def _b(v: str | None, default: bool = False) -> bool:
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Config:
    bot_token: str = ""
    admin_ids: list[int] = field(default_factory=list)
    shop_name: str = "自助发卡商店"
    shop_intro: str = "自动发卡 · 支付后秒发货"
    bot_username: str = ""           # 机器人用户名（不带 @），用于页面链接与页脚
    support_contact: str = ""
    db_path: str = "data/shop.db"
    host: str = "0.0.0.0"
    port: int = 8080
    public_url: str = ""          # 支付回调基地址，例如 https://shop.example.com
    order_ttl_minutes: int = 30
    order_keep_days: int = 7
    start_cooldown: int = 60      # 同一用户重复 /start 的冷却秒数，防刷
    react_per_second: float = 8.0 # 表情回应的令牌桶速率，防刷时别把 API 打满
    flood_new_per_minute: int = 0 # 每分钟最多服务多少个「首次访问的新用户」，0=不限
    block_anon_users: bool = False  # 只接待有 @用户名 的新用户（刷量时用）
    verify_new_users: bool = True   # 首次使用先过人机验证
    max_qty: int = 0            # 单笔最多买几份；0 = 不限制
    cny_per_usdt: float = 7.2
    # 易支付（支付宝/微信走这个通道）
    epay_gateway: str = ""
    epay_pid: str = ""
    epay_key: str = ""
    epay_alipay_type: str = "alipay"
    epay_wxpay_type: str = "wxpay"
    epay_sitename: str = ""       # 留空则用 shop_name
    # USDT-TRC20
    usdt_address: str = ""
    usdt_contract: str = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"
    trongrid_key: str = ""
    usdt_poll_seconds: int = 25
    # 轮询
    poll_timeout: int = 30
    test_mode: bool = False          # 允许所有人「测试下单」（免付款直接发货）
    debug: bool = False

    @property
    def epay_enabled(self) -> bool:
        return bool(self.epay_gateway and self.epay_pid and self.epay_key)

    @property
    def usdt_enabled(self) -> bool:
        return bool(self.usdt_address)

    def pay_methods(self) -> list[str]:
        out = []
        if self.epay_enabled:
            out += ["alipay", "wxpay"]
        if self.usdt_enabled:
            out.append("usdt")
        return out

    def notify_url(self) -> str:
        base = (self.public_url or "").rstrip("/")
        return f"{base}/epay/notify" if base else ""

    def return_url(self) -> str:
        base = (self.public_url or "").rstrip("/")
        return f"{base}/done" if base else ""

    def validate(self) -> list[str]:
        problems = []
        if not self.bot_token:
            problems.append("BOT_TOKEN 未配置")
        if not self.admin_ids:
            problems.append("ADMIN_IDS 未配置（管理员看不到管理菜单）")
        if self.epay_enabled and not self.public_url:
            problems.append("启用易支付时必须配置 PUBLIC_URL（用于异步回调）")
        if not self.pay_methods():
            problems.append("没有可用支付方式：请配置 EPAY_* 或 USDT_ADDRESS")
        return problems


def load_config(env_path: str = ".env") -> Config:
    file_env = _read_env_file(env_path)

    def get(key: str, default: str = "") -> str:
        return os.environ.get(key, file_env.get(key, default))

    cfg = Config()
    cfg.bot_token = get("BOT_TOKEN").strip()
    cfg.admin_ids = [int(x) for x in get("ADMIN_IDS").replace(" ", "").split(",") if x]
    cfg.shop_name = get("SHOP_NAME", cfg.shop_name)
    cfg.shop_intro = get("SHOP_INTRO", cfg.shop_intro)
    cfg.bot_username = (get("BOT_USERNAME", cfg.bot_username) or "").lstrip("@")
    cfg.support_contact = get("SUPPORT_CONTACT")
    cfg.db_path = get("DB_PATH", cfg.db_path)
    cfg.host = get("HOST", cfg.host)
    cfg.port = int(get("PORT", str(cfg.port)))
    cfg.public_url = get("PUBLIC_URL").strip()
    cfg.order_ttl_minutes = int(get("ORDER_TTL_MINUTES", str(cfg.order_ttl_minutes)))
    cfg.order_keep_days = int(get("ORDER_KEEP_DAYS", str(cfg.order_keep_days)))
    cfg.start_cooldown = int(get("START_COOLDOWN", str(cfg.start_cooldown)))
    cfg.react_per_second = float(get("REACT_PER_SECOND", str(cfg.react_per_second)))
    cfg.flood_new_per_minute = int(get("FLOOD_NEW_PER_MINUTE", str(cfg.flood_new_per_minute)))
    cfg.block_anon_users = get("BLOCK_ANON_USERS", "1" if cfg.block_anon_users else "0").strip() not in ("0", "false", "no", "off")
    cfg.verify_new_users = get("VERIFY_NEW_USERS", "1" if cfg.verify_new_users else "0").strip() not in ("0", "false", "no", "off")
    cfg.max_qty = int(get("MAX_QTY", str(cfg.max_qty)))
    cfg.cny_per_usdt = float(get("CNY_PER_USDT", str(cfg.cny_per_usdt)))
    cfg.epay_gateway = get("EPAY_GATEWAY").strip()
    cfg.epay_pid = get("EPAY_PID").strip()
    cfg.epay_key = get("EPAY_KEY").strip()
    cfg.epay_alipay_type = get("EPAY_ALIPAY_TYPE", cfg.epay_alipay_type)
    cfg.epay_wxpay_type = get("EPAY_WXPAY_TYPE", cfg.epay_wxpay_type)
    cfg.epay_sitename = get("EPAY_SITENAME") or cfg.shop_name
    cfg.usdt_address = get("USDT_ADDRESS").strip()
    cfg.usdt_contract = get("USDT_CONTRACT", cfg.usdt_contract)
    cfg.trongrid_key = get("TRONGRID_KEY").strip()
    cfg.usdt_poll_seconds = int(get("USDT_POLL_SECONDS", str(cfg.usdt_poll_seconds)))
    cfg.poll_timeout = int(get("POLL_TIMEOUT", str(cfg.poll_timeout)))
    cfg.test_mode = get("TEST_MODE", "1" if cfg.test_mode else "0").strip() not in ("0", "false", "no", "off")
    cfg.debug = _b(get("DEBUG") or None, False)
    return cfg
