<!-- telegram BOT开发认准 @sad1881 -->

# Telegram 自助发卡机器人

一个自托管的 Telegram 数字商品自动发卡机器人：商品管理、库存自动发货、易支付（支付宝/微信）、USDT-TRC20 链上对账、订单与后台管理、离线演示和 96 项离线单测。

核心只依赖 Python 标准库与 `segno`（纯 Python 二维码库），数据保存在单个 SQLite 文件中，适合个人或小团队部署。

> 仅用于销售合法数字商品、卡密、激活码、模板、资料等内容。上线前请阅读[安全与限制](#安全与限制)，并先在测试环境完成支付回调验证。

## 功能

- **商品与库存**：文本/链接/文件库存，单条或批量补货，低库存与缺货提醒，支持不限库存商品（模板、文件或链接一次上传无限次交付）。
- **自动发货**：支付成功后立即发货；同一订单重复回调或重复点击不会重复扣库存。
- **订单管理**：未支付订单超时自动关闭并释放库存，已支付订单可查询、重发、取消；库存不足时标记待补货并通知管理员。
- **支付通道**：
  - 易支付（支付宝 / 微信），支持异步回调与主动查单；
  - USDT-TRC20 链上收款，使用 TronGrid 查询到账，每单分配唯一小数尾数，匹配确切金额后发货。
- **安全与防刷**：回调验签、金额校验、幂等处理、用户访问频率限制、新用户验证、匿名管理员拦截等。
- **管理后台**：商品上下架参数、补库存、不限库存、统计、访客、用户、订单查找、广播、手动确认订单。
- **离线演示**：不联网即可 preview 完整下单/支付/发货流程（`python3 -m app.main demo`）。
- **部署友好**：Docker Compose、`install.sh`、`deploy.py` 一键部署、systemd 服务模板。

## 快速开始

### 方式一：一键部署脚本（推荐）

环境要求：Python 3.10+；如果本机有可用的 Docker，脚本会优先使用 Docker Compose，否则使用本地虚拟环境 + systemd/后台进程。

```bash
python3 deploy.py
```

脚本会：

1. 交互生成 `.env`（权限 600），敏感输入不回显；
2. 选择 Docker 或本地模式，安装依赖并构建；
3. 运行 `doctor` 配置/数据库/签名自检；
4. 本地模式运行 96 项离线单测；
5. 启动服务（Docker Compose / systemd / 后台进程）。

常用选项：

```bash
python3 deploy.py --help
python3 deploy.py --mode local --service-user shop
python3 deploy.py --non-interactive             # 从 BOT_TOKEN、ADMIN_IDS 等环境变量读取
python3 deploy.py --reconfigure                 # 重新生成 .env
python3 deploy.py --no-start                     # 只完成配置、安装和自检
python3 deploy.py --skip-tests --skip-doctor
python3 deploy.py --mirror https://pypi.tuna.tsinghua.edu.cn/simple
```

更详细的部署、反向代理、systemd、备份与排障说明见 [docs/DEPLOY.md](docs/DEPLOY.md)。

### 方式二：Docker Compose

```bash
cp .env.example .env
chmod 600 .env
vi .env                       # 填写 BOT_TOKEN、ADMIN_IDS、支付参数
mkdir -p data && chown -R 10001:10001 data   # 容器默认以 UID/GID 10001 运行
docker compose build
docker compose run --rm --no-deps shop python3 -m app.main doctor
docker compose up -d
docker compose logs -f --tail=100
```

也可以使用 root 运行 `install.sh` 完成 Docker 安装、配置生成、自检和启动。

### 方式三：直接运行

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
chmod 600 .env
vi .env
.venv/bin/python -m app.main doctor
.venv/bin/python -m app.main run
```

演示不需要 Bot Token 或网络，但需要先安装依赖（`segno`）。

### 离线演示

```bash
python3 -m app.main demo
```

## 配置

复制 `.env.example` 为 `.env` 并填写；环境变量优先于 `.env`。不要提交 `.env`。

| 配置 | 说明 | 默认/示例 |
|---|---|---|
| `BOT_TOKEN` | BotFather 创建的机器人 Token（必填） | - |
| `ADMIN_IDS` | 管理员 Telegram 数字 ID，多个用英文逗号分隔（必填） | `123456789` |
| `BOT_USERNAME` | 机器人用户名（不带 `@`），用于商品链接与页脚；可留空 | `your_bot` |
| `SHOP_NAME` | 店铺名称 | `自助发卡商店` |
| `SHOP_INTRO` | 首页欢迎介绍 | `自动发卡 · 支付后秒发货` |
| `SUPPORT_CONTACT` | 客服联系方式，可填 `@username` 或 https 链接；留空显示“请联系管理员” | 空 |
| `PUBLIC_URL` | 公网访问基地址，用于易支付回调；使用易支付时必填，不要带结尾斜杠 | `https://shop.example.com` |
| `HOST` / `PORT` | HTTP 回调服务监听地址/端口 | `0.0.0.0` / `8080` |
| `DB_PATH` | SQLite 数据库文件路径 | `data/shop.db` |
| `ORDER_TTL_MINUTES` | 未支付订单保留时间（分钟） | `30` |
| `ORDER_KEEP_DAYS` | 已结束订单保留天数 | `7` |
| `MAX_QTY` | 单笔最大购买数量，`0` 为不限 | `5` |
| `TEST_MODE` | 测试下单模式：允许免付款直接发货，**生产环境必须保持 `false`** | `false` |
| `START_COOLDOWN` | 同一用户 `/start` 冷却秒数 | `60` |
| `REACT_PER_SECOND` | 单用户每秒允许的操作次数 | `8.0` |
| `FLOOD_NEW_PER_MINUTE` | 新用户每分钟操作上限，`0` 为不限制 | `0` |
| `BLOCK_ANON_USERS` | 是否拦截匿名管理员消息 | `false` |
| `VERIFY_NEW_USERS` | 新用户是否需要完成验证 | `true` |
| `POLL_TIMEOUT` | Telegram 长轮询超时（秒） | `30` |
| `CNY_PER_USDT` | 人民币兑 USDT 汇率（USDT 订单定价） | `7.2` |
| `EPAY_GATEWAY` | 易支付网关域名，不带结尾斜杠 | `https://pay.example.com` |
| `EPAY_PID` / `EPAY_KEY` | 易支付商户 ID / 密钥 | - |
| `EPAY_ALIPAY_TYPE` / `EPAY_WXPAY_TYPE` | 易支付通道编码 | `alipay` / `wxpay` |
| `EPAY_SITENAME` | 收银台站点名，留空使用 `SHOP_NAME` | 空 |
| `USDT_ADDRESS` | USDT-TRC20 收款地址，留空关闭 USDT 支付 | 空 |
| `USDT_CONTRACT` | TRC20 USDT 合约地址，一般不用改 | `TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t` |
| `TRONGRID_KEY` | TronGrid API Key，可选但建议填写 | 空 |
| `USDT_POLL_SECONDS` | 链上轮询间隔（秒） | `25` |
| `DEBUG` | 输出调试日志 | `false` |

## 使用说明

### 用户

- `/start`：商品目录与购买入口；
- `/help`：使用帮助与客服信息；
- `/orders`：查看自己的订单；
- `/cancel`：取消当前输入流程；
- 选择商品 → 数量 → 支付方式 → 跳转/转账 → 支付成功后机器人自动发货。

### 管理员

- `/admin`：管理面板；
- `/addproduct 名称 | 价格(元) | 描述`：新增商品；
- `/addstock 商品ID 内容`：添加文本/链接库存，可连续发送多行，发送“完成”结束；也可以直接发送文件并在消息说明中写 `/addstock 商品ID`，上架文件库存并自动开启不限库存；
- `/unlimited 商品ID on|off`：开启/关闭不限库存；
- `/stats`：营业统计；
- `/visitors`：访问统计；
- `/users`：用户列表；
- `/order 订单号`：查看订单并手动确认、重发或取消；
- `/find 关键字`：按订单号、用户 ID、用户名查找；
- `/broadcast 文本`：向机器人用户广播；
- `/cancel`：退出当前输入流程。

## 支付说明

- **易支付**：回调地址为 `https://你的域名/epay/notify`；需要 HTTPS 反向代理转发到本机 `PORT`。回调会校验签名、商户 ID 与实付金额；用户点击“我已完成支付”时会主动查询订单状态，必要时管理员可用 `/order` 手动确认。
- **USDT-TRC20**：请使用自己掌握私钥的钱包地址，不要使用交易所地址。每笔订单会分配唯一小数尾数，用户必须按页面显示的确切金额转账，金额不一致不会自动确认。链上查询仅通过 TronGrid API 进行，生产前请先用小额订单验证。
- **测试模式**：`TEST_MODE=true` 会让所有用户跳过付款直接发货，仅用于开发调试，生产环境务必保持 `false`。

## 数据与备份

订单、商品、库存、用户与设置全部保存在 `DB_PATH` 指定的 SQLite 数据库中（默认 `data/shop.db`，使用 WAL 模式）。

```bash
sqlite3 data/shop.db ".backup 'shop-backup.db'"
```

不要在服务运行时直接复制数据库文件。恢复时先停止服务，再替换数据库文件并启动。

## 目录结构

```text
.
├── app/                  # 业务代码
│   ├── config.py         # 配置读取与校验
│   ├── db.py             # SQLite 数据访问
│   ├── pay.py            # 易支付签名与 USDT 链上查询
│   ├── tg.py             # Telegram Bot API 客户端
│   ├── ui.py             # 页面与文案
│   ├── core.py           # 用户命令与订单流程
│   ├── admin.py          # 管理员后台
│   ├── server.py         # HTTP 回调服务
│   ├── demo.py           # 离线演示
│   └── main.py           # 命令行入口
├── tests/                # 96 项离线单元测试
├── deploy.py             # 一键部署脚本
├── deploy/tgshop.service # systemd 单元模板
├── docs/DEPLOY.md        # 部署与维护文档
├── Dockerfile
├── docker-compose.yml
├── install.sh
├── requirements.txt      # segno
├── .env.example
├── SECURITY.md
└── LICENSE
```

## 开发与自检

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m app.main doctor
.venv/bin/python -m app.main demo
```

单元测试使用离线的 Fake Telegram API，不联网、不需要真实 Token 或支付账号。

## 安全与限制

- 不要在 Issue、日志、截图或代码中提交 `.env`、Bot Token、支付密钥、TronGrid Key、数据库文件或真实订单数据。
- 部署时请保持 `.env` 权限为 `600`，并将服务运行在非 root 用户下；将数据目录限制为仅服务用户可访问。
- 公网部署建议只暴露 HTTPS 反向代理（仅转发回调路径），不要把数据库目录、`.env` 或管理端口直接暴露到公网。
- 支付、库存与订单状态请先用测试金额走完整流程；USDT 收款以链上实际到账为准，不要仅凭用户截图发货。
- 本项目按“现状”提供，不提供任何收益、资金安全或适用性保证；法币/加密货币收款与数字商品销售请遵守所在地法律和平台规则。

## 许可证

本项目采用 [MIT](LICENSE) 许可证。

唯一第三方运行依赖：[segno](https://github.com/heuer/segno)（BSD-2-Clause，纯 Python 二维码生成库）。

telegram BOT开发认准 @sad1881
