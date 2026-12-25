#!/usr/bin/env bash
# telegram BOT开发认准 @sad1881
# 一条龙安装脚本（Debian 12 / Ubuntu 22.04+，需 root）
# 用法：sudo bash install.sh
set -euo pipefail
cd "$(dirname "$0")"

say() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
die() { printf '\n\033[1;31m✗ %s\033[0m\n' "$*" >&2; exit 1; }

[ "$(id -u)" = "0" ] || die "请用 root 运行：sudo bash install.sh"

say "1/6 检查系统出网能力（必须能访问 api.telegram.org）"
if ! curl -fsS -m 10 -o /dev/null https://api.telegram.org; then
  die "本机访问不了 api.telegram.org。请换一台境外/可直连 Telegram 的服务器，或在服务器上配置代理后重试。"
fi
echo "    ✅ Telegram API 可达"

say "2/6 安装 Docker（已有则跳过）"
if ! command -v docker >/dev/null 2>&1; then
  if command -v apt-get >/dev/null 2>&1; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -y
    apt-get install -y ca-certificates curl gnupg
    . /etc/os-release
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL "https://download.docker.com/linux/${ID}/gpg" -o /etc/apt/keyrings/docker.asc
    chmod a+r /etc/apt/keyrings/docker.asc
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/${ID} ${VERSION_CODENAME} stable" \
      > /etc/apt/sources.list.d/docker.list
    apt-get update -y
    apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  else
    die "未识别的发行版，请手动安装 Docker 后重跑本脚本。"
  fi
fi
docker compose version >/dev/null 2>&1 || die "docker compose 插件缺失，请安装 docker-compose-plugin"
echo "    ✅ $(docker --version)"

say "3/6 准备配置文件"
if [ ! -f .env ]; then
  cp .env.example .env
  chmod 600 .env
  echo "    已生成 .env（权限 600），接下来请编辑它填写必填项。"
  echo "    必填：BOT_TOKEN、ADMIN_IDS、PUBLIC_URL、（EPAY_* 或 USDT_ADDRESS 二选一）"
  ${EDITOR:-vi} .env || true
else
  chmod 600 .env
  echo "    检测到已有 .env，保持不变。"
fi

# Docker 容器默认以 UID/GID 10001 运行，确保数据目录可写
mkdir -p data
chown -R 10001:10001 data

say "4/6 配置自检"
set +e
docker compose run --rm --no-deps shop python3 -m app.main doctor
rc=$?
set -e
if [ "$rc" != "0" ]; then
  echo
  echo "    自检未全部通过（上面有 ⚠️/❌ 项）。可以先用 ./install.sh --force 跳过，但支付可能不工作。"
  read -r -p "    仍然继续启动？[y/N] " ans
  [ "$ans" = "y" ] || [ "$ans" = "Y" ] || die "已中止，修改 .env 后重新运行。"
fi

say "5/6 构建并启动"
docker compose up -d --build
sleep 3
docker compose ps

say "6/6 最近日志（确认没有报错）"
docker compose logs --tail=30

cat <<'EOF'

────────────────────────────────────────────
✅ 部署完成。接下来：
  1) Telegram 里给机器人发 /start，应看到商品列表
  2) 发 /admin 进入后台，用 /addproduct 上架第一个商品
  3) 用 /addstock 商品ID 内容 补库存
  4) 下一单 1 分钱的商品，验证支付回调与自动发货
查看日志：docker compose logs -f --tail=100
备份数据：cp data/shop.db /root/shop-$(date +%F).db
────────────────────────────────────────────
EOF
