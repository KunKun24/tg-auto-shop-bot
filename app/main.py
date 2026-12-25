# telegram BOT开发认准 @sad1881
"""命令行入口：run / demo / doctor。"""
from __future__ import annotations

import argparse
import logging
import sys

from .config import load_config
from .core import App
from .db import Store
from .pay import TronGrid, epay_sign, epay_verify, usdt_unit_micro
from .server import start_server
from .tg import TgApi, TgError

log = logging.getLogger("shopbot")


def build_app(cfg, api) -> App:
    store = Store(cfg.db_path, usdt_unit_fn=lambda c: usdt_unit_micro(c, cfg.cny_per_usdt))
    return App(cfg, store, api)


def doctor(cfg) -> int:
    print("== 配置检查 ==")
    problems = cfg.validate()
    print(f"  店铺名称: {cfg.shop_name}")
    print(f"  Bot Token: {'已配置' if cfg.bot_token else '❌ 缺失'}")
    print(f"  管理员: {cfg.admin_ids or '❌ 缺失'}")
    print(f"  支付方式: {cfg.pay_methods() or '❌ 无'}")
    print(f"  回调地址: {cfg.notify_url() or '未设置'}")
    print(f"  数据库: {cfg.db_path}")
    print(f"  USDT 地址: {cfg.usdt_address or '-'}")
    for p in problems:
        print(f"  ⚠️ {p}")

    print("== 本地自检 ==")
    try:
        store = Store(cfg.db_path, usdt_unit_fn=lambda c: usdt_unit_micro(c, cfg.cny_per_usdt))
        store.stats()
        print("  ✅ 数据库可读写(含建表/查询)")
    except Exception as exc:
        print(f"  ❌ 数据库异常: {exc}")
        return 1

    if cfg.epay_enabled:
        form = {"pid": cfg.epay_pid, "out_trade_no": "DOCTOR1",
                "money": "1.00", "trade_status": "TRADE_SUCCESS"}
        form["sign"] = epay_sign(form, cfg.epay_key)
        ok, why = epay_verify(cfg, form)
        print(f"  {'✅' if ok else '❌'} 易支付签名自检: {why}")

    if cfg.usdt_enabled:
        try:
            n = len(TronGrid(api_key=cfg.trongrid_key).incoming_usdt(cfg.usdt_address, 0, limit=1))
            print(f"  ✅ TronGrid 可访问（返回 {n} 条历史收款）")
        except Exception as exc:
            print(f"  ⚠️ TronGrid 访问失败: {exc}")

    if cfg.bot_token:
        try:
            me = TgApi(cfg.bot_token).call("getMe")
            print(f"  ✅ Bot 可用: @{me.get('username')}")
        except TgError as exc:
            print(f"  ❌ Bot Token 校验失败: {exc}")

    return 0 if not problems else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="shopbot", description="Telegram 自助发卡机器人")
    parser.add_argument("command", nargs="?", default="run",
                        choices=["run", "demo", "doctor"], help="run=正式运行 demo=离线演示 doctor=自检")
    parser.add_argument("--env", default=".env", help="配置文件路径，默认 .env")
    parser.add_argument("--debug", action="store_true", help="输出调试日志")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )

    if args.command == "demo":
        from .demo import run_demo
        return run_demo()

    cfg = load_config(args.env)
    if args.command == "doctor":
        return doctor(cfg)

    problems = cfg.validate()
    for p in problems:
        log.warning("配置问题: %s", p)
    if not cfg.bot_token:
        log.error("缺少 BOT_TOKEN，退出。可先运行 python3 -m app.main demo 预览效果。")
        return 2

    app = build_app(cfg, TgApi(cfg.bot_token))
    try:
        app.api.set_my_commands([
            {"command": "start", "description": "打开商店"},
            {"command": "orders", "description": "我的订单"},
            {"command": "help", "description": "使用说明"},
        ])
    except TgError as exc:
        log.warning("setMyCommands 失败: %s", exc)

    if cfg.public_url:
        start_server(app, cfg.host, cfg.port)
    else:
        log.warning("未配置 PUBLIC_URL：易支付无法接收异步回调，只能用 /order 手动确认")

    log.info("店铺「%s」启动，支付方式: %s", cfg.shop_name, ",".join(cfg.pay_methods()) or "无")
    try:
        app.run_forever()
    except KeyboardInterrupt:
        log.info("收到中断，退出")
        app.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
