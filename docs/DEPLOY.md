<!-- telegram BOT开发认准 @sad1881 -->

# 部署与维护

## 1. 环境要求

- Python 3.10+（Docker 镜像使用 python:3.12-slim）
- 可访问 Telegram Bot API 与（使用 USDT 时）TronGrid 的网络
- 易支付需要公网 HTTPS 地址，并能将 `/epay/notify` 等回调请求转发到机器人 HTTP 服务
- 可选：Docker 24+ 与 Docker Compose v2；systemd 用于本地模式开机自启

## 2. 一键部署脚本

```bash
python3 deploy.py
```

`deploy.py` 会按以下流程执行：

1. 生成 `.env`（权限 600）；已存在的 `.env` 默认保留，需修改时使用 `--reconfigure` 或手动编辑；
2. 优先选择 Docker Compose；没有可用 Docker 时进入本地虚拟环境模式；
3. 安装依赖、运行 `doctor` 自检和离线单元测试（Docker 模式跳过本地单测）；
4. 启动服务：Docker Compose、systemd（root 且有 systemd 时）或后台进程。

常用选项：

```bash
python3 deploy.py --help
python3 deploy.py --mode docker
python3 deploy.py --mode local --service-user shop
python3 deploy.py --non-interactive
python3 deploy.py --reconfigure --no-start
python3 deploy.py --skip-tests --skip-doctor
python3 deploy.py --mirror https://pypi.tuna.tsinghua.edu.cn/simple
```

`--non-interactive` 从命令行或环境变量读取配置；敏感配置建议通过环境变量或在交互模式输入，避免以命令行参数出现在进程列表和 shell 历史中。

## 3. Docker Compose

```bash
cp .env.example .env
chmod 600 .env
vi .env
mkdir -p data && chown -R 10001:10001 data   # 容器默认以 UID/GID 10001 运行
docker compose build
docker compose run --rm --no-deps shop python3 -m app.main doctor
docker compose up -d
docker compose logs -f --tail=100
```

如果不想使用 10001，可导出 `SHOP_UID=$(id -u)` 与 `SHOP_GID=$(id -g)` 后再运行 `docker compose`，同时确保 `data/` 对该 UID 可写。Docker 模式只持久化 `data/` 目录，请保持 `DB_PATH=data/shop.db`（或 `data/` 下的其他路径）。

`install.sh` 是面向 Debian/Ubuntu 的 Docker 一键脚本（需要 root），会安装 Docker、生成 `.env`、调整数据目录权限、执行自检并启动。

注意：`Dockerfile` 只会复制 `app/` 与 `requirements.txt`，`tests/` 不进入镜像；本地单元测试请在项目目录的虚拟环境中运行。

## 4. 本地虚拟环境与 systemd

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
chmod 600 .env
vi .env
.venv/bin/python -m app.main doctor
.venv/bin/python -m app.main run
```

`deploy.py --mode local` 会尝试安装 `/etc/systemd/system/tgshop.service` 并启用；“deploy/tgshop.service”是模板，部署脚本会在其中替换项目路径、Python 路径、环境文件路径与运行用户。

手工安装 systemd（在项目根目录、root 身份）：

```bash
sed "s#__PROJECT_DIR__#$(pwd)#g; s#__PYTHON__#$(pwd)/.venv/bin/python#g; s#__ENV_FILE__#$(pwd)/.env#g; s#__USER__#shop#g" \
  deploy/tgshop.service > /etc/systemd/system/tgshop.service
systemctl daemon-reload
systemctl enable --now tgshop
```

请确保运行用户对项目目录和 `data/`、`logs/` 有读写权限。

## 5. HTTPS 反向代理

易支付回调需要公网 HTTPS。以 Nginx 为例（只转发回调与用户返回页，具体路径以实际部署为准）：

```nginx
server {
    listen 443 ssl;
    server_name shop.example.com;
    # ssl_certificate / ssl_certificate_key 按实际证书配置

    location /epay/notify {
        proxy_pass http://127.0.0.1:8080;
    }
    location /done {
        proxy_pass http://127.0.0.1:8080;
    }
}
```

如果 HTTP 服务只用于接收支付回调，建议不要把它直接暴露到公网，并确保 `.env`、`data/`、`logs/` 不会被 Web 服务器提供下载。

## 6. 备份与恢复

数据在 `DB_PATH`（默认 `data/shop.db`）的 SQLite 文件中，使用 WAL 模式。运行时备份请使用 SQLite 在线备份：

```bash
sqlite3 data/shop.db ".backup 'shop-backup.db'"
```

恢复：

1. 停止机器人服务；
2. 备份当前数据库；
3. 用备份文件替换 `data/shop.db`（同时删除或处理残留的 `-wal`/`-shm` 文件前请确认备份快照一致）；
4. 启动服务并查看日志。

## 7. 升级与排障

- 升级前备份 `data/shop.db` 和 `.env`。
- 更新代码后重新安装依赖（本地模式）或重新构建镜像（Docker 模式），先运行 `doctor`。
- 日志：本地后台模式写入 `logs/service.log`；Docker 使用 `docker compose logs`。
- `doctor` 检查配置、SQLite 读写和（启用时）易支付签名、TronGrid 访问、Bot Token 可用性。
- 如果 Bot Token 校验失败：确认 Token 正确、服务器可访问 api.telegram.org，并确认没有把同一 Token 同时用于多个轮询实例。
- 如果易支付回调未到账：检查 `PUBLIC_URL`、反向代理、`/epay/notify` 公网可达性以及商户密钥；必要时用 `/order 订单号` 手动确认。

## 8. 安全清单

- [ ] `.env` 权限为 600，且不在版本控制中
- [ ] `TEST_MODE=false`
- [ ] 已使用专用 Bot、专用支付商户号与最小权限账号
- [ ] 已完成真实环境小额支付/到账测试
- [ ] 反向代理启用 HTTPS，数据库和后台不对外暴露
- [ ] 定期备份 `data/shop.db`
