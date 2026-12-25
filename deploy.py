# telegram BOT开发认准 @sad1881
"""Telegram 自助发卡机器人一键部署脚本。

用法：python3 deploy.py [选项]
默认流程：生成 .env -> 安装依赖 -> doctor 自检 -> 离线单测 -> 启动服务。
"""
from __future__ import annotations

import argparse
import getpass
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENV_FILE = ROOT / ".env"
VENV_DIR = ROOT / ".venv"
VENV_PY = VENV_DIR / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
SERVICE_NAME = "tgshop"
SERVICE_FILE = Path("/etc/systemd/system") / f"{SERVICE_NAME}.service"
PID_FILE = ROOT / "data" / "shopbot.pid"
LOG_DIR = ROOT / "logs"

DEFAULTS = {
    "BOT_TOKEN": "",
    "ADMIN_IDS": "",
    "BOT_USERNAME": "",
    "SHOP_NAME": "自助发卡商店",
    "SHOP_INTRO": "自动发卡 · 支付后秒发货",
    "SUPPORT_CONTACT": "",
    "PUBLIC_URL": "",
    "HOST": "0.0.0.0",
    "PORT": "8080",
    "ORDER_TTL_MINUTES": "30",
    "ORDER_KEEP_DAYS": "7",
    "MAX_QTY": "5",
    "START_COOLDOWN": "60",
    "REACT_PER_SECOND": "8.0",
    "FLOOD_NEW_PER_MINUTE": "0",
    "BLOCK_ANON_USERS": "false",
    "VERIFY_NEW_USERS": "true",
    "POLL_TIMEOUT": "30",
    "CNY_PER_USDT": "7.2",
    "TEST_MODE": "false",
    "EPAY_GATEWAY": "",
    "EPAY_PID": "",
    "EPAY_KEY": "",
    "EPAY_ALIPAY_TYPE": "alipay",
    "EPAY_WXPAY_TYPE": "wxpay",
    "EPAY_SITENAME": "",
    "USDT_ADDRESS": "",
    "USDT_CONTRACT": "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t",
    "TRONGRID_KEY": "",
    "USDT_POLL_SECONDS": "25",
    "DB_PATH": "data/shop.db",
    "DEBUG": "false",
}

ENV_ORDER = [
    "BOT_TOKEN", "ADMIN_IDS", "BOT_USERNAME", "SHOP_NAME", "SHOP_INTRO",
    "SUPPORT_CONTACT", "PUBLIC_URL", "HOST", "PORT", "ORDER_TTL_MINUTES",
    "ORDER_KEEP_DAYS", "MAX_QTY", "START_COOLDOWN", "REACT_PER_SECOND",
    "FLOOD_NEW_PER_MINUTE", "BLOCK_ANON_USERS", "VERIFY_NEW_USERS",
    "POLL_TIMEOUT", "CNY_PER_USDT", "TEST_MODE", "EPAY_GATEWAY", "EPAY_PID",
    "EPAY_KEY", "EPAY_ALIPAY_TYPE", "EPAY_WXPAY_TYPE", "EPAY_SITENAME",
    "USDT_ADDRESS", "USDT_CONTRACT", "TRONGRID_KEY", "USDT_POLL_SECONDS",
    "DB_PATH", "DEBUG",
]

FLAG_MAP = {
    "BOT_TOKEN": "bot_token",
    "ADMIN_IDS": "admin_ids",
    "BOT_USERNAME": "bot_username",
    "SHOP_NAME": "shop_name",
    "SHOP_INTRO": "shop_intro",
    "SUPPORT_CONTACT": "support_contact",
    "PUBLIC_URL": "public_url",
    "HOST": "host",
    "PORT": "port",
    "ORDER_TTL_MINUTES": "order_ttl_minutes",
    "MAX_QTY": "max_qty",
    "EPAY_GATEWAY": "epay_gateway",
    "EPAY_PID": "epay_pid",
    "EPAY_KEY": "epay_key",
    "USDT_ADDRESS": "usdt_address",
    "TRONGRID_KEY": "trongrid_key",
    "DB_PATH": "db_path",
}

PROMPTS = [
    ("BOT_TOKEN", "Bot Token（@BotFather 获取，必填）", True, True),
    ("ADMIN_IDS", "管理员 Telegram 数字 ID（逗号分隔，必填）", False, True),
    ("BOT_USERNAME", "机器人用户名（不带 @，可留空）", False, False),
    ("SHOP_NAME", "店铺名称", False, False),
    ("SHOP_INTRO", "首页介绍", False, False),
    ("SUPPORT_CONTACT", "客服联系方式（@user 或 https 链接，可留空）", False, False),
    ("PUBLIC_URL", "公网访问地址（如 https://shop.example.com；用易支付必填）", False, False),
    ("EPAY_GATEWAY", "易支付网关（不用易支付直接回车）", False, False),
    ("EPAY_PID", "易支付商户 ID（不用易支付直接回车）", False, False),
    ("EPAY_KEY", "易支付密钥（不用易支付直接回车）", True, False),
    ("USDT_ADDRESS", "USDT-TRC20 收款地址（不用 USDT 直接回车）", False, False),
    ("TRONGRID_KEY", "TronGrid API Key（可选，不用可回车）", True, False),
]

ARGS = None
configured_values = {}


def info(message: str) -> None:
    print(f"[*] {message}")


def ok(message: str) -> None:
    print(f"[✓] {message}")


def warn(message: str) -> None:
    print(f"[!] {message}")


def die(message: str, code: int = 1) -> None:
    print(f"[✗] {message}", file=sys.stderr)
    raise SystemExit(code)


def run(cmd, check=True, capture=False, cwd=ROOT, env=None):
    cmd = [str(part) for part in cmd]
    print("  $ " + " ".join(shlex.quote(part) for part in cmd))
    if ARGS is not None and ARGS.dry_run:
        return subprocess.CompletedProcess(cmd, 0, "", "")
    try:
        proc = subprocess.run(
            cmd, cwd=str(cwd), text=True, env=env,
            stdout=subprocess.PIPE if capture else None,
            stderr=subprocess.PIPE if capture else None,
        )
    except OSError as exc:
        if check:
            die(f"执行失败：{cmd[0]}: {exc}")
        return subprocess.CompletedProcess(cmd, 127, "", str(exc))
    if check and proc.returncode != 0:
        if capture:
            if proc.stdout:
                print(proc.stdout)
            if proc.stderr:
                print(proc.stderr, file=sys.stderr)
        die(f"命令执行失败（退出码 {proc.returncode}）")
    return proc


def load_existing_env(path: Path) -> dict:
    values = {}
    if not path.is_file():
        return values
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError as exc:
        die(f"读取 {path} 失败：{exc}")
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            values[key] = value
    return values


def override_value(key: str):
    dest = FLAG_MAP.get(key)
    if dest and getattr(ARGS, dest, None) is not None:
        return str(getattr(ARGS, dest))
    env_value = os.environ.get(key)
    if env_value is not None:
        return env_value
    return None


def write_env(path: Path, values: dict) -> None:
    lines = [
        "# telegram BOT开发认准 @sad1881",
        "# Generated by deploy.py. Keep this file private (chmod 600).",
        "",
    ]
    ordered = list(ENV_ORDER)
    for key in sorted(k for k in values if k not in ENV_ORDER):
        ordered.append(key)
    for key in ordered:
        value = values.get(key, "")
        value = " ".join(str(value).splitlines()).strip()
        lines.append(f"{key}={value}")
    text = "\n".join(lines) + "\n"
    if ARGS.dry_run:
        info(f"[dry-run] 将写入 {path}（共 {len(values)} 项，内容不打印以免泄露密钥）")
        return
    try:
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(path, 0o600)
    except OSError as exc:
        die(f"写入 {path} 失败：{exc}")
    ok(f"已写入 {path}（权限 600）")


def is_placeholder(key: str, value: str) -> bool:
    value = value.strip()
    if key == "BOT_TOKEN":
        return value.startswith("replace_with") or "AAxxxxxxxx" in value
    if key == "EPAY_KEY":
        return value in ("your_epay_secret_key", "REPLACE_ME")
    if key == "EPAY_GATEWAY":
        host = urllib.parse.urlparse(value).hostname or ""
        return host == "pay.example.com"
    if key == "PUBLIC_URL":
        host = urllib.parse.urlparse(value).hostname or ""
        return host == "shop.example.com"
    return False


def validate(values: dict):
    errors = []
    warnings = []
    token = values.get("BOT_TOKEN", "").strip()
    if not token:
        errors.append("BOT_TOKEN 不能为空")
    elif is_placeholder("BOT_TOKEN", token):
        errors.append("BOT_TOKEN 仍是示例占位值，请填写 @BotFather 的真实 Token")
    elif not re.fullmatch(r"\d{5,}:[A-Za-z0-9_-]{20,}", token):
        errors.append("BOT_TOKEN 格式不正确")

    admins = values.get("ADMIN_IDS", "").strip()
    if not admins:
        errors.append("ADMIN_IDS 不能为空")
    elif not all(part.strip().isdigit() for part in admins.split(",") if part.strip()):
        errors.append("ADMIN_IDS 应为逗号分隔的数字 ID")
    elif any(not part.strip().isdigit() for part in admins.split(",")):
        errors.append("ADMIN_IDS 中存在空项或非数字")

    port = values.get("PORT", "8080").strip()
    if not port.isdigit() or not (1 <= int(port) <= 65535):
        errors.append("PORT 应为 1-65535 的整数")

    public_url = values.get("PUBLIC_URL", "").strip().rstrip("/")
    values["PUBLIC_URL"] = public_url
    if public_url:
        parsed = urllib.parse.urlparse(public_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            errors.append("PUBLIC_URL 需为 http(s):// 开头的完整地址")
        elif is_placeholder("PUBLIC_URL", public_url):
            errors.append("PUBLIC_URL 仍是示例域名，请改为你的公网地址")
        elif parsed.scheme != "https":
            warnings.append("PUBLIC_URL 未使用 HTTPS；生产环境请使用 HTTPS")

    epay_fields = ("EPAY_GATEWAY", "EPAY_PID", "EPAY_KEY")
    epay_on = any(values.get(key, "").strip() for key in epay_fields)
    if epay_on:
        for key in epay_fields:
            if not values.get(key, "").strip():
                errors.append(f"启用易支付时必须填写 {key}")
            elif is_placeholder(key, values[key]):
                errors.append(f"{key} 仍是示例占位值，请填写真实配置")
        if not public_url:
            errors.append("启用易支付时必须填写 PUBLIC_URL（公网回调地址）")

    usdt_address = values.get("USDT_ADDRESS", "").strip()
    if usdt_address and not re.fullmatch(r"T[1-9A-HJ-NP-Za-km-z]{33}", usdt_address):
        errors.append("USDT_ADDRESS 格式不正确（应为 T 开头的 TRC20 地址）")

    if not epay_on and not usdt_address:
        errors.append("至少配置一种支付方式：易支付（EPAY_*）或 USDT_ADDRESS")

    if values.get("TEST_MODE", "false").strip().lower() not in ("0", "false", "no", "off"):
        warnings.append("TEST_MODE 已开启，所有用户可免付款发货；生产环境请设为 false")
    return errors, warnings


def configure_env() -> dict:
    existing_file = ENV_FILE.is_file()
    existing = load_existing_env(ENV_FILE) if existing_file else {}
    flags_used = [key for key, dest in FLAG_MAP.items() if getattr(ARGS, dest, None) is not None]

    if existing_file and not ARGS.reconfigure:
        if flags_used:
            die("已存在 .env；要修改配置请加 --reconfigure，或手动编辑 .env")
        try:
            os.chmod(ENV_FILE, 0o600)
        except OSError:
            pass
        info("检测到已有 .env，保持不变（使用 --reconfigure 可重新生成）")
        values = dict(DEFAULTS)
        values.update(existing)
        values["BOT_USERNAME"] = (values.get("BOT_USERNAME", "") or "").lstrip("@")
        if values.get("BOT_USERNAME") == "your_bot":
            values["BOT_USERNAME"] = ""
        errors, warnings = validate(values)
        for message in warnings:
            warn(message)
        if errors:
            for message in errors:
                print(f"  - {message}", file=sys.stderr)
            die("现有 .env 配置校验失败，请修正后重试", 2)
        return values

    values = dict(DEFAULTS)
    if existing:
        values.update(existing)
    for key in list(values):
        value = override_value(key)
        if value is not None:
            values[key] = value.strip()

    if not ARGS.non_interactive:
        for key, label, secret, required in PROMPTS:
            override = override_value(key)
            if override is not None:
                values[key] = override.strip()
                continue
            current = values.get(key, "")
            hint = f" [{('已配置，回车保持' if secret and current else current)}]" if current else ""
            prompt = f"{label}{hint}: "
            while True:
                raw = getpass.getpass(prompt) if secret else input(prompt)
                raw = raw.strip()
                if raw:
                    values[key] = raw
                    break
                if current:
                    values[key] = current
                    break
                if not required:
                    values[key] = ""
                    break
                print("  该项必填，请重新输入。")

    values["BOT_USERNAME"] = (values.get("BOT_USERNAME", "") or "").lstrip("@")
    if values.get("BOT_USERNAME") == "your_bot":
        values["BOT_USERNAME"] = ""
    values["PUBLIC_URL"] = values.get("PUBLIC_URL", "").strip().rstrip("/")
    values["EPAY_GATEWAY"] = values.get("EPAY_GATEWAY", "").strip().rstrip("/")

    errors, warnings = validate(values)
    for message in warnings:
        warn(message)
    if errors:
        for message in errors:
            print(f"  - {message}", file=sys.stderr)
        die("配置校验失败，未写入 .env", 2)

    if existing_file and not ARGS.dry_run:
        backup = ENV_FILE.with_name(f".env.bak-{time.strftime('%Y%m%d-%H%M%S')}")
        try:
            shutil.copy2(ENV_FILE, backup)
            os.chmod(backup, 0o600)
            info(f"已备份原配置到 {backup.name}")
        except OSError as exc:
            warn(f"备份原 .env 失败：{exc}")

    write_env(ENV_FILE, values)
    ok("配置已就绪")
    return values


def docker_available() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        compose = subprocess.run(["docker", "compose", "version"], capture_output=True, text=True)
        daemon = subprocess.run(["docker", "info"], capture_output=True, text=True)
    except OSError:
        return False
    return compose.returncode == 0 and daemon.returncode == 0


def ensure_venv() -> None:
    if VENV_PY.is_file():
        return
    info("创建虚拟环境 .venv")
    if ARGS.dry_run:
        return
    run([sys.executable, "-m", "venv", str(VENV_DIR)])
    if not VENV_PY.is_file():
        die("虚拟环境创建失败（请安装 python3-venv）")


def run_doctor_local() -> bool:
    if ARGS.skip_doctor:
        info("已跳过 doctor 自检（--skip-doctor）")
        return True
    info("运行部署自检（doctor）")
    proc = run([str(VENV_PY), "-m", "app.main", "doctor", "--env", str(ENV_FILE)], check=False)
    if proc.returncode == 0:
        ok("doctor 自检通过")
        return True
    if ARGS.non_interactive:
        die("doctor 自检未通过，请修复 .env 后重试（或使用 --skip-doctor 跳过）", 3)
    answer = input("doctor 自检未通过，仍然继续启动？[y/N] ").strip().lower()
    if answer not in ("y", "yes"):
        die("已中止，请修复 .env 后重试", 3)
    return False


def local_deploy() -> None:
    if sys.version_info < (3, 10):
        die("本地模式需要 Python 3.10 或更高版本")
    ensure_venv()
    if not ARGS.skip_install:
        cmd = [str(VENV_PY), "-m", "pip", "install", "-r", str(ROOT / "requirements.txt")]
        if ARGS.mirror:
            cmd += ["-i", ARGS.mirror]
        info("安装 Python 依赖")
        run(cmd)
    if not ARGS.skip_tests:
        info("运行离线单元测试")
        run([str(VENV_PY), "-m", "unittest", "discover", "-s", "tests", "-v"])
    run_doctor_local()

    if ARGS.no_start:
        info("未启动服务（--no-start）。手动启动命令：")
        print(f"  cd {shlex.quote(str(ROOT))} && {shlex.quote(str(VENV_PY))} -m app.main run --env {shlex.quote(str(ENV_FILE))}")
        return

    can_systemd = (
        os.name == "posix"
        and hasattr(os, "geteuid")
        and os.geteuid() == 0
        and shutil.which("systemctl") is not None
        and Path("/run/systemd/system").is_dir()
        and not ARGS.no_service
    )
    if can_systemd:
        install_systemd_service()
    else:
        start_background()


def service_user() -> str:
    if ARGS.service_user:
        return ARGS.service_user
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return os.environ.get("SUDO_USER") or "root"
    return getpass.getuser()


def install_systemd_service() -> None:
    user = service_user()
    if os.name == "posix":
        try:
            import pwd
            pwd.getpwnam(user)
        except KeyError:
            die(f"服务用户不存在：{user}（可用 --service-user 指定已有用户）")
    template = (ROOT / "deploy" / "tgshop.service").read_text(encoding="utf-8")
    unit = (
        template.replace("__PROJECT_DIR__", str(ROOT))
        .replace("__PYTHON__", str(VENV_PY))
        .replace("__ENV_FILE__", str(ENV_FILE))
        .replace("__USER__", user)
    )
    if ARGS.dry_run:
        info(f"[dry-run] 将写入 {SERVICE_FILE} 并启用 {SERVICE_NAME}")
        return
    try:
        SERVICE_FILE.write_text(unit, encoding="utf-8")
        os.chmod(SERVICE_FILE, 0o644)
    except OSError as exc:
        die(f"写入 systemd 单元失败：{exc}")
    info("重新加载 systemd 并启动服务")
    run(["systemctl", "daemon-reload"])
    run(["systemctl", "enable", "--now", SERVICE_NAME])
    run(["systemctl", "--no-pager", "--full", "status", SERVICE_NAME], check=False)
    ok(f"systemd 服务已启动（{SERVICE_NAME}），查看日志：journalctl -u {SERVICE_NAME} -f")


def start_background() -> None:
    if ARGS.dry_run:
        info("[dry-run] 将后台启动 python -m app.main run")
        return
    if PID_FILE.is_file():
        try:
            old_pid = int(PID_FILE.read_text(encoding="utf-8").strip())
            os.kill(old_pid, 0)
            info(f"检测到后台进程已在运行（PID {old_pid}），跳过启动")
            return
        except (ValueError, OSError):
            PID_FILE.unlink(missing_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    PID_FILE.parent.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / "service.log"
    log_handle = open(log_path, "ab")
    try:
        proc = subprocess.Popen(
            [str(VENV_PY), "-m", "app.main", "run", "--env", str(ENV_FILE)],
            cwd=str(ROOT), stdin=subprocess.DEVNULL,
            stdout=log_handle, stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    except OSError as exc:
        log_handle.close()
        die(f"后台启动失败：{exc}")
    log_handle.close()
    time.sleep(1.5)
    if proc.poll() is not None:
        die(f"后台启动失败，进程已退出；查看日志 {log_path}")
    PID_FILE.write_text(str(proc.pid), encoding="utf-8")
    ok(f"已后台启动（PID {proc.pid}），日志：{log_path}")
    info(f"停止命令：kill $(cat {shlex.quote(str(PID_FILE))})")


def docker_deploy() -> None:
    if not docker_available():
        die("Docker 或 Docker Compose 不可用（需要 docker CLI、compose 插件和可访问的 daemon）")
    db_path = (configured_values or {}).get("DB_PATH", "data/shop.db").replace("\\", "/")
    if db_path.startswith("./"):
        db_path = db_path[2:]
    if not db_path.startswith("data/"):
        warn("Docker 模式只持久化 data/ 目录；当前 DB_PATH 不在 data/ 下，请确认或改为 data/shop.db")
    data_dir = ROOT / "data"
    if ARGS.dry_run:
        info(f"[dry-run] 将准备数据目录 {data_dir} 并设置容器 UID/GID")
    else:
        data_dir.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "geteuid") and os.geteuid() == 0 and hasattr(os, "chown"):
            uid = int(os.environ.setdefault("SHOP_UID", "10001"))
            gid = int(os.environ.setdefault("SHOP_GID", "10001"))
            for item in [data_dir, *data_dir.rglob("*")]:
                try:
                    os.chown(item, uid, gid)
                except OSError:
                    pass
        else:
            os.environ.setdefault("SHOP_UID", str(os.getuid()))
            os.environ.setdefault("SHOP_GID", str(os.getgid()))
    info(f"容器用户 UID:GID = {os.environ.get('SHOP_UID', '10001')}:{os.environ.get('SHOP_GID', '10001')}")
    if ARGS.skip_tests:
        info("Docker 模式不运行本地单元测试")
    else:
        info("Docker 模式跳过本地单元测试（镜像不包含 tests）")
    if not ARGS.skip_install:
        info("构建 Docker 镜像")
        run(["docker", "compose", "build"])
    if not ARGS.skip_doctor:
        info("在容器内运行 doctor 自检")
        proc = run(
            ["docker", "compose", "run", "--rm", "--no-deps", "shop",
             "python3", "-m", "app.main", "doctor"],
            check=False,
        )
        if proc.returncode != 0:
            if ARGS.non_interactive:
                die("doctor 自检未通过，请检查 .env 与容器日志（或使用 --skip-doctor 跳过）", 3)
            answer = input("doctor 自检未通过，仍然继续启动？[y/N] ").strip().lower()
            if answer not in ("y", "yes"):
                die("已中止，请修复 .env 后重试", 3)
    if ARGS.no_start:
        info("未启动服务（--no-start）。启动命令：docker compose up -d")
        return
    info("启动 Docker Compose 服务")
    run(["docker", "compose", "up", "-d"])
    run(["docker", "compose", "ps"], check=False)
    ok("Docker 服务已启动，查看日志：docker compose logs -f --tail=100")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Telegram 自助发卡机器人一键部署脚本",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  python3 deploy.py\n"
            "  python3 deploy.py --mode local --service-user shop\n"
            "  BOT_TOKEN=... ADMIN_IDS=... PUBLIC_URL=... EPAY_GATEWAY=... EPAY_PID=... EPAY_KEY=... \\\n"
            "    python3 deploy.py --non-interactive\n"
        ),
    )
    parser.add_argument("--mode", choices=["auto", "docker", "local"], default="auto",
                        help="部署模式；auto 优先使用 Docker，否则本地虚拟环境")
    parser.add_argument("--non-interactive", action="store_true", help="不交互，从命令行/环境变量读取配置")
    parser.add_argument("--reconfigure", action="store_true", help="重新生成已有 .env（会先备份）")
    parser.add_argument("--skip-install", action="store_true", help="跳过依赖安装/镜像构建")
    parser.add_argument("--skip-tests", action="store_true", help="跳过离线单元测试")
    parser.add_argument("--skip-doctor", action="store_true", help="跳过 doctor 自检")
    parser.add_argument("--no-start", action="store_true", help="完成部署准备但不启动服务")
    parser.add_argument("--no-service", action="store_true", help="本地模式不安装 systemd，使用后台进程")
    parser.add_argument("--service-user", default="", help="systemd 运行用户（默认当前用户或 SUDO_USER）")
    parser.add_argument("--mirror", default="", help="pip 镜像地址（可选）")
    parser.add_argument("--dry-run", action="store_true", help="只打印将执行的操作，不实际修改/启动")
    parser.add_argument("--bot-token", help="Bot Token")
    parser.add_argument("--admin-ids", help="管理员 Telegram ID，逗号分隔")
    parser.add_argument("--bot-username", help="机器人用户名（不带 @）")
    parser.add_argument("--shop-name", help="店铺名称")
    parser.add_argument("--shop-intro", help="首页介绍")
    parser.add_argument("--support-contact", help="客服联系方式")
    parser.add_argument("--public-url", help="公网访问地址（易支付必填）")
    parser.add_argument("--host", help="HTTP 监听地址")
    parser.add_argument("--port", help="HTTP 监听端口")
    parser.add_argument("--db-path", help="SQLite 数据库路径")
    parser.add_argument("--order-ttl-minutes", help="未支付订单保留分钟数")
    parser.add_argument("--max-qty", help="单笔最大购买数量（0 为不限）")
    parser.add_argument("--epay-gateway", help="易支付网关")
    parser.add_argument("--epay-pid", help="易支付商户 ID")
    parser.add_argument("--epay-key", help="易支付密钥")
    parser.add_argument("--usdt-address", help="USDT-TRC20 收款地址")
    parser.add_argument("--trongrid-key", help="TronGrid API Key")
    return parser


def main(argv=None) -> int:
    global ARGS, configured_values
    ARGS = build_parser().parse_args(argv)
    if ARGS.mode == "local" and sys.version_info < (3, 10):
        die("本地模式需要 Python 3.10 或更高版本")
    if ARGS.mode == "docker" and not docker_available():
        die("指定了 --mode docker，但 Docker/Docker Compose 不可用")

    info("Telegram 自助发卡机器人 · 一键部署")
    values = configure_env()
    configured_values = values

    if ARGS.mode == "auto":
        mode = "docker" if docker_available() else "local"
    else:
        mode = ARGS.mode
    info(f"部署模式：{mode}")
    if mode == "docker":
        docker_deploy()
    else:
        local_deploy()

    print()
    ok("部署流程结束")
    print(f"  店铺：{values.get('SHOP_NAME', '')}")
    print(f"  管理员：{values.get('ADMIN_IDS', '')}")
    print(f"  支付方式：{'易支付' if values.get('EPAY_GATEWAY') else ''}"
          f"{' + ' if values.get('EPAY_GATEWAY') and values.get('USDT_ADDRESS') else ''}"
          f"{'USDT-TRC20' if values.get('USDT_ADDRESS') else ''}")
    print(f"  配置文件：{ENV_FILE}")
    print("  后续：在 Telegram 给机器人发送 /start，并用 /admin 进入后台。")
    print("  详细说明见 README.md 与 docs/DEPLOY.md。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n已取消", file=sys.stderr)
        raise SystemExit(130)
