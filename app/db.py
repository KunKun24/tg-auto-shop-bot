# telegram BOT开发认准 @sad1881
"""SQLite 数据层：商品 / 库存(卡密) / 订单 / 发货记录 / 用户 / 审计日志。

金额约定：
  * 人民币一律用「分」整数存储（amount_cents）
  * USDT 用「微 USDT」整数存储（1 USDT = 1_000_000）
  * 时间一律 epoch 秒整数
"""
from __future__ import annotations

import json
import os
import secrets
import sqlite3
import string
import threading
import time
from contextlib import contextmanager

NO_ALPHABET = string.ascii_uppercase + string.digits

SCHEMA = """
CREATE TABLE IF NOT EXISTS products(
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  name          TEXT    NOT NULL,
  description   TEXT    NOT NULL DEFAULT '',
  price_cents   INTEGER NOT NULL,
  usdt_unit_micro INTEGER,
  active        INTEGER NOT NULL DEFAULT 1,
  unlimited     INTEGER NOT NULL DEFAULT 0,   -- 1=不限库存，同一文件可无限次发货
  photo         TEXT    NOT NULL DEFAULT '',   -- 商品图片：Telegram file_id
  attrs         TEXT    NOT NULL DEFAULT '{}', -- 商品资料(JSON)：版本/语言/运行环境/交付方式/有效期
  created_at    INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS product_media(
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  product_id  INTEGER NOT NULL,
  kind        TEXT    NOT NULL DEFAULT 'photo',   -- photo | video
  file_id     TEXT    NOT NULL,
  created_at  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_media_pid ON product_media(product_id, id);

CREATE TABLE IF NOT EXISTS stock(
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  product_id  INTEGER NOT NULL,
  kind        TEXT    NOT NULL DEFAULT 'text',
  content     TEXT    NOT NULL,
  file_name   TEXT,
  status      TEXT    NOT NULL DEFAULT 'available',
  order_id    INTEGER,
  created_at  INTEGER NOT NULL,
  sold_at     INTEGER
);
CREATE INDEX IF NOT EXISTS idx_stock_pid_status ON stock(product_id, status);

CREATE TABLE IF NOT EXISTS orders(
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  no             TEXT    NOT NULL UNIQUE,
  user_id        INTEGER NOT NULL,
  username       TEXT,
  product_id     INTEGER NOT NULL,
  product_name   TEXT    NOT NULL,
  qty            INTEGER NOT NULL,
  amount_cents   INTEGER NOT NULL,
  amount_micro   INTEGER,
  tag_cents      INTEGER,
  pay_method     TEXT    NOT NULL,
  status         TEXT    NOT NULL,
  pay_ref        TEXT,
  created_at     INTEGER NOT NULL,
  expires_at     INTEGER NOT NULL,
  paid_at        INTEGER,
  delivered_at   INTEGER
);
CREATE INDEX IF NOT EXISTS idx_orders_status_exp ON orders(status, expires_at);
CREATE INDEX IF NOT EXISTS idx_orders_user ON orders(user_id, created_at);

CREATE TABLE IF NOT EXISTS deliveries(
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  order_id   INTEGER NOT NULL,
  stock_id   INTEGER,
  kind       TEXT    NOT NULL,
  content    TEXT    NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_deliveries_order ON deliveries(order_id);

CREATE TABLE IF NOT EXISTS users(
  user_id      INTEGER PRIMARY KEY,
  username     TEXT,
  first_name   TEXT,
  created_at   INTEGER NOT NULL,
  orders_count INTEGER NOT NULL DEFAULT 0,
  spent_cents  INTEGER NOT NULL DEFAULT 0,
  last_seen    INTEGER NOT NULL DEFAULT 0,
  verified     INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS blocked_users(
  user_id    INTEGER PRIMARY KEY,
  username   TEXT,
  first_name TEXT,
  created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_blocked_ts ON blocked_users(created_at);

CREATE TABLE IF NOT EXISTS pending_verify(
  user_id    INTEGER PRIMARY KEY,
  answer     INTEGER NOT NULL,
  token      TEXT NOT NULL,
  created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS settings(
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit(
  id     INTEGER PRIMARY KEY AUTOINCREMENT,
  ts     INTEGER NOT NULL,
  actor  TEXT,
  action TEXT NOT NULL,
  detail TEXT
);
"""

PAID_STATUSES = ("paid", "delivered", "paid_no_stock")


def now() -> int:
    return int(time.time())


def new_order_no() -> str:
    stamp = time.strftime("%y%m%d", time.localtime())
    tail = "".join(secrets.choice(NO_ALPHABET) for _ in range(6))
    return f"SP{stamp}{tail}"


class Store:
    def __init__(self, path: str, usdt_unit_fn=None):
        self.path = path
        parent = os.path.dirname(os.path.abspath(path))
        os.makedirs(parent, exist_ok=True)
        self._local = threading.local()
        self.usdt_unit_fn = usdt_unit_fn  # (price_cents) -> micro
        self._init()

    # ---------------------------------------------------------------- 连接
    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, isolation_level=None,
                                check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA busy_timeout=30000")
            c.execute("PRAGMA foreign_keys=ON")
            self._local.conn = c
        return c

    def _init(self) -> None:
        c = self.conn()
        c.executescript(SCHEMA)
        self._migrate(c)

    @staticmethod
    def _migrate(c: sqlite3.Connection) -> None:
        """轻量迁移：给旧库补新列，不破坏已有数据。"""
        cols = {r["name"] for r in c.execute("PRAGMA table_info(products)")}
        if "unlimited" not in cols:
            c.execute("ALTER TABLE products ADD COLUMN unlimited INTEGER NOT NULL DEFAULT 0")
        if "photo" not in cols:
            c.execute("ALTER TABLE products ADD COLUMN photo TEXT NOT NULL DEFAULT ''")
        if "attrs" not in cols:
            c.execute("ALTER TABLE products ADD COLUMN attrs TEXT NOT NULL DEFAULT '{}'")
        ucols = {r["name"] for r in c.execute("PRAGMA table_info(users)")}
        if "last_seen" not in ucols:
            c.execute("ALTER TABLE users ADD COLUMN last_seen INTEGER NOT NULL DEFAULT 0")
        if "verified" not in ucols:
            # 老用户默认已通过验证，避免升级后全体被拦
            c.execute("ALTER TABLE users ADD COLUMN verified INTEGER NOT NULL DEFAULT 1")

    # ---------------------------------------------------------------- 商品媒体（多图/视频）
    def add_media(self, product_id: int, kind: str, file_id: str) -> int:
        with self.tx() as c:
            cur = c.execute(
                "INSERT INTO product_media(product_id, kind, file_id, created_at) VALUES(?,?,?,?)",
                (product_id, "video" if kind == "video" else "photo", file_id, now()),
            )
            return int(cur.lastrowid)

    def media_list(self, product_id: int) -> list[sqlite3.Row]:
        return list(self.conn().execute(
            "SELECT id, kind, file_id FROM product_media WHERE product_id=? ORDER BY id LIMIT 10",
            (product_id,),
        ))

    def clear_media(self, product_id: int) -> int:
        with self.tx() as c:
            return c.execute("DELETE FROM product_media WHERE product_id=?", (product_id,)).rowcount

    @contextmanager
    def tx(self):
        c = self.conn()
        c.execute("BEGIN IMMEDIATE")
        try:
            yield c
        except Exception:
            c.execute("ROLLBACK")
            raise
        else:
            c.execute("COMMIT")

    # ---------------------------------------------------------------- 工具
    def _one(self, sql: str, args=()) -> sqlite3.Row | None:
        return self.conn().execute(sql, args).fetchone()

    def _all(self, sql: str, args=()) -> list[sqlite3.Row]:
        return self.conn().execute(sql, args).fetchall()

    def audit(self, actor: str, action: str, detail: str = "") -> None:
        self.conn().execute(
            "INSERT INTO audit(ts, actor, action, detail) VALUES(?,?,?,?)",
            (now(), actor, action, detail),
        )

    # ---------------------------------------------------------------- 用户
    def add_blocked(self, user_id: int, username: str = "", first_name: str = "") -> None:
        """记录被防刷配额挡下的新号，只给管理员看，不进用户表。"""
        self.conn().execute(
            "INSERT INTO blocked_users(user_id, username, first_name, created_at) VALUES(?,?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET created_at=excluded.created_at",
            (int(user_id), username or "", first_name or "", now()),
        )

    def blocked_page(self, offset: int = 0, limit: int = 8):
        rows = self._all(
            "SELECT * FROM blocked_users ORDER BY created_at DESC, user_id DESC LIMIT ? OFFSET ?",
            (int(limit), int(offset)),
        )
        total = self._one("SELECT COUNT(*) n FROM blocked_users")
        return rows, int(total["n"]) if total else 0

    def blocked_total(self) -> int:
        row = self._one("SELECT COUNT(*) n FROM blocked_users")
        return int(row["n"]) if row else 0

    def purge_blocked(self, keep_days: int = 7) -> int:
        cur = self.conn().execute(
            "DELETE FROM blocked_users WHERE created_at < ?", (now() - int(keep_days) * 86400,)
        )
        return cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0

    def delete_users(self, user_ids) -> int:
        """批量删用户行；有订单的用户不删（保留真实客户）。"""
        ids = [int(x) for x in user_ids]
        if not ids:
            return 0
        marks = ",".join("?" * len(ids))
        rows = self._all(
            f"SELECT DISTINCT user_id FROM orders WHERE user_id IN ({marks})", tuple(ids)
        )
        keep = {int(r["user_id"]) for r in rows}
        target = [x for x in ids if x not in keep]
        if not target:
            return 0
        marks = ",".join("?" * len(target))
        cur = self.conn().execute(f"DELETE FROM users WHERE user_id IN ({marks})", tuple(target))
        return cur.rowcount or 0

    def zombie_users(self, since: int = 0, until: int = 0) -> list:
        """疑似僵尸：没有用户名、没有订单、注册时间落在指定区间。"""
        sql = (
            "SELECT u.* FROM users u "
            "WHERE (u.username IS NULL OR u.username='') "
            "AND NOT EXISTS (SELECT 1 FROM orders o WHERE o.user_id=u.user_id) "
            "AND u.created_at>=? AND u.created_at<=?"
            " ORDER BY u.created_at"
        )
        return self._all(sql, (int(since), int(until) or now()))

    def has_user(self, user_id: int) -> bool:
        row = self.conn().execute("SELECT 1 FROM users WHERE user_id=?", (int(user_id),)).fetchone()
        return bool(row)

    # ---------------------------------------------------------------- 人机验证
    def put_challenge(self, user_id: int, answer: int, token: str) -> None:
        """验证题写入数据库，机器人重启后旧按钮依然有效。"""
        self.conn().execute(
            "INSERT INTO pending_verify(user_id, answer, token, created_at) VALUES(?,?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET answer=excluded.answer, token=excluded.token, "
            "created_at=excluded.created_at",
            (int(user_id), int(answer), token, now()),
        )

    def get_challenge(self, user_id: int):
        return self.conn().execute(
            "SELECT * FROM pending_verify WHERE user_id=?", (int(user_id),)
        ).fetchone()

    def drop_challenge(self, user_id: int) -> None:
        self.conn().execute("DELETE FROM pending_verify WHERE user_id=?", (int(user_id),))

    def purge_challenges(self, max_age: int = 86400) -> int:
        cur = self.conn().execute("DELETE FROM pending_verify WHERE created_at < ?", (now() - int(max_age),))
        return cur.rowcount

    def touch_user(self, user_id: int, username: str = "", first_name: str = "") -> None:
        ts = now()
        self.conn().execute(
            "INSERT INTO users(user_id, username, first_name, created_at, last_seen, verified) "
            "VALUES(?,?,?,?,?,0) "
            "ON CONFLICT(user_id) DO UPDATE SET username=excluded.username, "
            "first_name=excluded.first_name, last_seen=excluded.last_seen",
            (user_id, username, first_name, ts, ts),
        )

    def is_verified(self, user_id: int) -> bool:
        row = self.conn().execute(
            "SELECT verified FROM users WHERE user_id=?", (int(user_id),)
        ).fetchone()
        return bool(row and row["verified"])

    def set_user_verified(self, user_id: int, on: bool = True) -> None:
        self.conn().execute(
            "UPDATE users SET verified=? WHERE user_id=?", (1 if on else 0, int(user_id))
        )

    def active_users(self, days: int) -> int:
        """近 N 天有互动的去重用户数（月活/日活）。"""
        cutoff = now() - int(days) * 86400
        row = self._one("SELECT COUNT(*) n FROM users WHERE last_seen>=?", (cutoff,))
        return int(row["n"]) if row else 0

    def users_page(self, offset: int = 0, limit: int = 8):
        """后台用户列表：按最近活跃排序，返回 (本页用户, 总人数)。"""
        rows = self._all(
            "SELECT * FROM users ORDER BY last_seen DESC, user_id DESC LIMIT ? OFFSET ?",
            (int(limit), int(offset)),
        )
        total = self._one("SELECT COUNT(*) n FROM users")
        return rows, int(total["n"]) if total else 0

    def user(self, user_id: int) -> sqlite3.Row | None:
        return self._one("SELECT * FROM users WHERE user_id=?", (user_id,))

    def test_orders(self, user_id: int) -> int:
        r = self._one("SELECT COUNT(*) n FROM orders WHERE user_id=? AND pay_ref='TEST'", (int(user_id),))
        return int(r["n"]) if r else 0

    def user_orders(self, user_id: int, limit: int = 10) -> list[sqlite3.Row]:
        return self._all(
            "SELECT * FROM orders WHERE user_id=? ORDER BY id DESC LIMIT ?", (user_id, limit)
        )

    # ---------------------------------------------------------------- 商品
    def add_product(self, name: str, price_cents: int, description: str = "",
                    usdt_unit_micro: int | None = None) -> int:
        if price_cents <= 0:
            raise ValueError("价格必须大于 0")
        unit = usdt_unit_micro
        if unit is None and self.usdt_unit_fn is not None:
            unit = self.usdt_unit_fn(price_cents)
        with self.tx() as c:
            cur = c.execute(
                "INSERT INTO products(name, description, price_cents, usdt_unit_micro, created_at) "
                "VALUES(?,?,?,?,?)",
                (name, description, price_cents, unit, now()),
            )
            return int(cur.lastrowid)

    def set_product_active(self, product_id: int, active: bool) -> None:
        self.conn().execute("UPDATE products SET active=? WHERE id=?", (1 if active else 0, product_id))

    def set_all_unlimited(self, on: bool = True) -> int:
        """把所有商品统一设为不限量（或全部关掉），返回影响行数。"""
        with self.tx() as c:
            cur = c.execute("UPDATE products SET unlimited=?", (1 if on else 0,))
            return int(cur.rowcount or 0)

    def set_product_name(self, product_id: int, name: str) -> None:
        if not (name or "").strip():
            raise ValueError("商品名称不能为空")
        with self.tx() as c:
            c.execute("UPDATE products SET name=? WHERE id=?", (name.strip()[:80], int(product_id)))

    def set_product_desc(self, product_id: int, desc: str) -> None:
        with self.tx() as c:
            c.execute("UPDATE products SET description=? WHERE id=?", ((desc or "").strip()[:500], int(product_id)))

    def set_product_price(self, product_id: int, price_cents: int) -> None:
        """后台改价：只改售价，已成交订单金额不动。"""
        price_cents = int(price_cents)
        if price_cents <= 0:
            raise ValueError("价格必须大于 0")
        with self.tx() as c:
            c.execute("UPDATE products SET price_cents=? WHERE id=?", (price_cents, product_id))

    def set_product_unlimited(self, product_id: int, on: bool = True) -> None:
        """不限库存：同一份文件/链接可无限次发货，不再消耗库存。"""
        self.conn().execute("UPDATE products SET unlimited=? WHERE id=?",
                            (1 if on else 0, product_id))

    def set_product_attrs(self, product_id: int, attrs: dict) -> None:
        """商品资料：版本/语言/运行环境/交付方式/有效期。"""
        clean = {str(k): str(v or "") for k, v in (attrs or {}).items() if str(v or "").strip()}
        self.conn().execute("UPDATE products SET attrs=? WHERE id=?",
                            (json.dumps(clean, ensure_ascii=False), product_id))

    def product_attrs(self, product_id: int) -> dict:
        row = self._one("SELECT attrs FROM products WHERE id=?", (product_id,))
        if not row:
            return {}
        try:
            data = json.loads(row["attrs"] or "{}")
        except (ValueError, TypeError):
            return {}
        return data if isinstance(data, dict) else {}

    def get_setting(self, key: str, default: str = "") -> str:
        row = self._one("SELECT value FROM settings WHERE key=?", (key,))
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        with self.tx() as c:
            c.execute("INSERT INTO settings(key, value) VALUES(?, ?) "
                      "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    def delete_product(self, product_id: int) -> bool:
        """彻底删除商品及其库存；历史订单与已发货记录保留。"""
        with self.tx() as c:
            cur = c.execute("DELETE FROM products WHERE id=?", (product_id,))
            if not cur.rowcount:
                return False
            c.execute("DELETE FROM stock WHERE product_id=?", (product_id,))
        return True

    def set_product_photo(self, product_id: int, photo: str) -> None:
        """商品图片：存 Telegram file_id（空字符串 = 无图）。"""
        self.conn().execute("UPDATE products SET photo=? WHERE id=?", (photo or "", product_id))

    def sold_count(self, product_id: int) -> int:
        """已成交量（仅统计已发货订单的份数）。"""
        row = self._one(
            "SELECT COALESCE(SUM(qty), 0) AS n FROM orders "
            "WHERE product_id=? AND status='delivered'",
            (product_id,),
        )
        return int(row["n"]) if row else 0

    def update_product(self, product_id: int, name=None, price_cents=None,
                       description=None, usdt_unit_micro=None) -> None:
        row = self.product(product_id)
        if not row:
            return
        name = row["name"] if name is None else name
        price = row["price_cents"] if price_cents is None else price_cents
        desc = row["description"] if description is None else description
        if usdt_unit_micro is None and price_cents is not None and self.usdt_unit_fn is not None:
            usdt_unit_micro = self.usdt_unit_fn(price)
        unit = row["usdt_unit_micro"] if usdt_unit_micro is None else usdt_unit_micro
        self.conn().execute(
            "UPDATE products SET name=?, price_cents=?, description=?, usdt_unit_micro=? WHERE id=?",
            (name, price, desc, unit, product_id),
        )

    def product(self, product_id: int) -> sqlite3.Row | None:
        return self._one("SELECT * FROM products WHERE id=?", (product_id,))

    def products(self, include_inactive: bool = False) -> list[sqlite3.Row]:
        sql = "SELECT * FROM products"
        if not include_inactive:
            sql += " WHERE active=1"
        return self._all(sql + " ORDER BY id")

    def stock_count(self, product_id: int) -> int:
        row = self._one(
            "SELECT COUNT(*) AS n FROM stock WHERE product_id=? AND status='available'",
            (product_id,),
        )
        return int(row["n"])

    # ---------------------------------------------------------------- 库存
    def add_stock(self, product_id: int, kind: str, content: str,
                  file_name: str | None = None) -> int:
        if not content.strip():
            raise ValueError("卡密/链接不能为空")
        if kind not in ("text", "file"):
            raise ValueError("kind 只能是 text 或 file")
        with self.tx() as c:
            cur = c.execute(
                "INSERT INTO stock(product_id, kind, content, file_name, created_at) VALUES(?,?,?,?,?)",
                (product_id, kind, content, file_name, now()),
            )
            return int(cur.lastrowid)

    def available_stock(self, product_id: int, limit: int = 20) -> list[sqlite3.Row]:
        """当前可发货的内容（提取源码包用）。"""
        return self._all(
            "SELECT * FROM stock WHERE product_id=? AND status='available' ORDER BY id LIMIT ?",
            (int(product_id), int(limit)),
        )

    def replace_stock(self, product_id: int, kind: str, content: str,
                      file_name: str | None = None) -> int:
        """换掉商品当前的可售内容（改源码包用）：清空 available 再插一条。

        已售/reserved 的行不动，历史发货记录（deliveries）是副本，不受影响。
        """
        if not (content or "").strip():
            raise ValueError("文件或卡密不能为空")
        if kind not in ("text", "file"):
            raise ValueError("kind 只能是 text 或 file")
        with self.tx() as c:
            c.execute("DELETE FROM stock WHERE product_id=? AND status='available'", (int(product_id),))
            cur = c.execute(
                "INSERT INTO stock(product_id, kind, content, file_name, created_at) VALUES(?,?,?,?,?)",
                (int(product_id), kind, content, file_name, now()),
            )
            return int(cur.lastrowid)

    def add_stock_bulk(self, product_id: int, lines: list[str]) -> int:
        n = 0
        with self.tx() as c:
            ts = now()
            for line in lines:
                text = line.strip()
                if not text:
                    continue
                c.execute(
                    "INSERT INTO stock(product_id, kind, content, created_at) VALUES(?,?,?,?)",
                    (product_id, "text", text, ts),
                )
                n += 1
        return n

    def delete_unsold_stock(self, stock_id: int) -> bool:
        with self.tx() as c:
            cur = c.execute("DELETE FROM stock WHERE id=? AND status='available'", (stock_id,))
            return cur.rowcount > 0

    def stock_preview(self, product_id: int, limit: int = 10) -> list[sqlite3.Row]:
        return self._all(
            "SELECT * FROM stock WHERE product_id=? AND status='available' ORDER BY id LIMIT ?",
            (product_id, limit),
        )

    # ---------------------------------------------------------------- 订单
    def _usdt_tag(self, c: sqlite3.Connection) -> int:
        used = {
            int(r["tag_cents"])
            for r in c.execute(
                "SELECT tag_cents FROM orders WHERE pay_method='usdt' AND status='pending' "
                "AND tag_cents IS NOT NULL"
            )
        }
        for tag in range(1, 100):
            if tag not in used:
                return tag
        raise RuntimeError("USDT 待支付订单过多，请稍后再试")

    def create_order(self, user_id: int, username: str, product_id: int, qty: int,
                     pay_method: str, ttl_minutes: int, max_qty: int = 0):
        """返回 (order_row, None) 或 (None, 错误文案)。创建即锁定库存。"""
        if pay_method not in ("alipay", "wxpay", "usdt", "manual"):
            return None, "不支持的支付方式"
        if qty < 1:
            return None, "数量至少为 1"
        if max_qty > 0 and qty > max_qty:
            return None, f"数量需在 1 ~ {max_qty} 之间"
        with self.tx() as c:
            p = c.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
            if not p or not p["active"]:
                return None, "商品不存在或已下架"
            if p["unlimited"]:
                # 不限库存：有一条模板即可无限卖，不占用也不锁定库存
                tmpl = c.execute(
                    "SELECT id FROM stock WHERE product_id=? AND status='available' "
                    "ORDER BY id LIMIT 1",
                    (product_id,),
                ).fetchone()
                if not tmpl:
                    return None, "暂不可购买：请先为该商品上传文件或卡密"
                picked = []
            else:
                picked = c.execute(
                    "SELECT id FROM stock WHERE product_id=? AND status='available' "
                    "ORDER BY id LIMIT ?",
                    (product_id, qty),
                ).fetchall()
                if len(picked) < qty:
                    return None, f"库存不足（当前剩余 {self.stock_count(product_id)} 个）"

            no = new_order_no()
            ts = now()
            amount_cents = int(p["price_cents"]) * qty
            tag = None
            amount_micro = None
            if pay_method == "usdt":
                unit = p["usdt_unit_micro"] or (self.usdt_unit_fn(p["price_cents"]) if self.usdt_unit_fn else 0)
                tag = self._usdt_tag(c)
                amount_micro = int(unit) * qty + tag * 10_000  # 1 分 USDT = 10000 微
            cur = c.execute(
                "INSERT INTO orders(no, user_id, username, product_id, product_name, qty, "
                "amount_cents, amount_micro, tag_cents, pay_method, status, created_at, expires_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,'pending',?,?)",
                (no, user_id, username, product_id, p["name"], qty, amount_cents,
                 amount_micro, tag, pay_method, ts, ts + ttl_minutes * 60),
            )
            oid = int(cur.lastrowid)
            for r in picked:
                upd = c.execute(
                    "UPDATE stock SET status='reserved', order_id=? WHERE id=? AND status='available'",
                    (oid, r["id"]),
                )
                if upd.rowcount != 1:
                    raise RuntimeError("库存锁定失败，请重试")
            order = c.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
        return order, None

    def order(self, no: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM orders WHERE no=?", (no,))

    def order_by_id(self, oid: int) -> sqlite3.Row | None:
        return self._one("SELECT * FROM orders WHERE id=?", (oid,))

    def pending_order_count(self, user_id: int) -> int:
        row = self._one(
            "SELECT COUNT(*) AS n FROM orders WHERE user_id=? AND status='pending'", (user_id,)
        )
        return int(row["n"])

    def mark_paid(self, no: str, pay_ref: str = "", paid_cents: int | None = None,
                  paid_micro: int | None = None):
        """幂等入账。返回 (order, result)，result ∈ ok/already/not_found/cancelled/amount_mismatch。"""
        with self.tx() as c:
            o = c.execute("SELECT * FROM orders WHERE no=?", (no,)).fetchone()
            if not o:
                return None, "not_found"
            if o["status"] in ("paid", "delivered", "paid_no_stock"):
                return o, "already"
            if o["status"] in ("cancelled", "refunded"):
                return o, "cancelled"
            if paid_cents is not None and int(paid_cents) != int(o["amount_cents"]):
                return o, "amount_mismatch"
            if paid_micro is not None and o["amount_micro"] and int(paid_micro) != int(o["amount_micro"]):
                return o, "amount_mismatch"
            c.execute(
                "UPDATE orders SET status='paid', paid_at=?, pay_ref=? WHERE id=?",
                (now(), pay_ref, o["id"]),
            )
            self.audit("system", "order_paid", f"{no} ref={pay_ref}")
            return c.execute("SELECT * FROM orders WHERE id=?", (o["id"],)).fetchone(), "ok"

    def fulfill(self, order_id: int):
        """发货：把锁定/可用库存置为已售，写发货记录。返回 (ok, 内容列表, 原因)。"""
        with self.tx() as c:
            o = c.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
            if not o:
                return False, [], "not_found"
            if o["status"] == "delivered":
                rows = c.execute(
                    "SELECT * FROM deliveries WHERE order_id=? ORDER BY id", (order_id,)
                ).fetchall()
                return True, [dict(r) for r in rows], "already"
            p = c.execute("SELECT * FROM products WHERE id=?", (o["product_id"],)).fetchone()
            unlimited = bool(p and p["unlimited"])
            if unlimited:
                templates = c.execute(
                    "SELECT * FROM stock WHERE product_id=? AND status='available' ORDER BY id",
                    (o["product_id"],),
                ).fetchall()
                if not templates:
                    c.execute(
                        "UPDATE orders SET status='paid_no_stock', paid_at=COALESCE(paid_at, ?) "
                        "WHERE id=?",
                        (now(), order_id),
                    )
                    return False, [], "no_stock"
                # 数量超过模板数时循环取用（同一个文件可发多份）
                rows = [templates[i % len(templates)] for i in range(int(o["qty"]))]
            else:
                rows = c.execute(
                    "SELECT * FROM stock WHERE order_id=? AND status='reserved' ORDER BY id",
                    (order_id,),
                ).fetchall()
                need = int(o["qty"]) - len(rows)
                if need > 0:
                    extra = c.execute(
                        "SELECT * FROM stock WHERE product_id=? AND status='available' "
                        "ORDER BY id LIMIT ?",
                        (o["product_id"], need),
                    ).fetchall()
                    rows = list(rows) + list(extra)
            if len(rows) < int(o["qty"]):
                c.execute(
                    "UPDATE orders SET status='paid_no_stock', paid_at=COALESCE(paid_at, ?) WHERE id=?",
                    (now(), order_id),
                )
                return False, [], "no_stock"
            ts = now()
            items = []
            for r in rows:
                if not unlimited:
                    c.execute(
                        "UPDATE stock SET status='sold', sold_at=?, order_id=? WHERE id=?",
                        (ts, order_id, r["id"]),
                    )
                c.execute(
                    "INSERT INTO deliveries(order_id, stock_id, kind, content, created_at) "
                    "VALUES(?,?,?,?,?)",
                    (order_id, r["id"], r["kind"], r["content"], ts),
                )
                items.append({"kind": r["kind"], "content": r["content"], "file_name": r["file_name"]})
            c.execute(
                "UPDATE orders SET status='delivered', delivered_at=? WHERE id=?", (ts, order_id)
            )
            c.execute(
                "INSERT INTO users(user_id, created_at) VALUES(?, ?) "
                "ON CONFLICT(user_id) DO NOTHING",
                (o["user_id"], ts),
            )
            c.execute(
                "UPDATE users SET orders_count=orders_count+1, spent_cents=spent_cents+? "
                "WHERE user_id=?",
                (o["amount_cents"], o["user_id"]),
            )
            return True, items, "ok"

    def expire_due(self) -> list[str]:
        """过期未支付订单，释放锁定库存。"""
        with self.tx() as c:
            rows = c.execute(
                "SELECT id, no FROM orders WHERE status='pending' AND expires_at<=?", (now(),)
            ).fetchall()
            nos = []
            for r in rows:
                c.execute("UPDATE orders SET status='expired' WHERE id=?", (r["id"],))
                c.execute(
                    "UPDATE stock SET status='available', order_id=NULL "
                    "WHERE order_id=? AND status='reserved'",
                    (r["id"],),
                )
                nos.append(r["no"])
            return nos

    def cancel_order(self, order_id: int) -> bool:
        with self.tx() as c:
            o = c.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
            if not o or o["status"] not in ("pending", "paid_no_stock", "expired"):
                return False
            c.execute("UPDATE orders SET status='cancelled' WHERE id=?", (order_id,))
            c.execute(
                "UPDATE stock SET status='available', order_id=NULL "
                "WHERE order_id=? AND status='reserved'",
                (order_id,),
            )
            self.audit("admin", "order_cancel", o["no"])
            return True

    def delete_order(self, order_id: int) -> bool:
        """彻底删除一条订单（连同发货记录）；待支付订单先释放锁定的库存。"""
        with self.tx() as c:
            o = c.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
            if not o:
                return False
            c.execute(
                "UPDATE stock SET status='available', order_id=NULL "
                "WHERE order_id=? AND status='reserved'",
                (order_id,),
            )
            c.execute("DELETE FROM deliveries WHERE order_id=?", (order_id,))
            c.execute("DELETE FROM orders WHERE id=?", (order_id,))
            self.audit("admin", "order_delete", o["no"])
            return True

    def purge_orders(self, keep_days: int = 7) -> int:
        """清理超过保留天数的订单（含发货记录），返回删除条数。"""
        cutoff = now() - int(keep_days) * 86400
        with self.tx() as c:
            rows = c.execute("SELECT id FROM orders WHERE created_at < ?", (cutoff,)).fetchall()
            for r in rows:
                c.execute(
                    "UPDATE stock SET status='available', order_id=NULL "
                    "WHERE order_id=? AND status='reserved'",
                    (r["id"],),
                )
                c.execute("DELETE FROM deliveries WHERE order_id=?", (r["id"],))
                c.execute("DELETE FROM orders WHERE id=?", (r["id"],))
            if rows:
                self.audit("system", "orders_purged", str(len(rows)))
            return len(rows)

    def mark_refunded(self, order_id: int) -> bool:
        with self.tx() as c:
            o = c.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
            if not o:
                return False
            c.execute("UPDATE orders SET status='refunded' WHERE id=?", (order_id,))
            self.audit("admin", "order_refund", o["no"])
            return True

    def usdt_pending(self) -> list[sqlite3.Row]:
        return self._all(
            "SELECT * FROM orders WHERE pay_method='usdt' AND status='pending' "
            "AND expires_at > ? ORDER BY id",
            (now() - 3600,),
        )

    def all_user_ids(self) -> list[int]:
        """群发用：所有通过验证的用户（不含被拦截的）。"""
        return [int(r["user_id"]) for r in self._all("SELECT user_id FROM users ORDER BY user_id")]

    def recent_orders(self, limit: int = 10) -> list[sqlite3.Row]:
        return self._all("SELECT * FROM orders ORDER BY id DESC LIMIT ?", (limit,))

    def stock_listing(self, product_id: int, limit: int = 20) -> list[sqlite3.Row]:
        return self._all(
            "SELECT * FROM stock WHERE product_id=? AND status='available' ORDER BY id LIMIT ?",
            (product_id, limit),
        )

    # ---------------------------------------------------------------- 统计
    def stats(self) -> dict:
        ts = now()
        tm = time.localtime(ts)
        day_start = int(time.mktime((tm.tm_year, tm.tm_mon, tm.tm_mday, 0, 0, 0, 0, 0, -1)))
        def q(sql, args=()):
            return self._one(sql, args)
        total = q("SELECT COUNT(*) n, COALESCE(SUM(amount_cents),0) s FROM orders WHERE status='delivered'")
        today = q(
            "SELECT COUNT(*) n, COALESCE(SUM(amount_cents),0) s FROM orders "
            "WHERE status='delivered' AND delivered_at>=?",
            (day_start,),
        )
        pending = q("SELECT COUNT(*) n FROM orders WHERE status='pending'")
        waiting = q("SELECT COUNT(*) n FROM orders WHERE status='paid_no_stock'")
        users = q("SELECT COUNT(*) n FROM users")
        mau = q("SELECT COUNT(*) n FROM users WHERE last_seen>=?", (ts - 30 * 86400,))
        dau = q("SELECT COUNT(*) n FROM users WHERE last_seen>=?", (ts - 86400,))
        low = self._all(
            "SELECT p.id, p.name, COUNT(s.id) AS n FROM products p "
            "LEFT JOIN stock s ON s.product_id=p.id AND s.status='available' "
            "WHERE p.active=1 AND p.unlimited=0 GROUP BY p.id HAVING n < 3"
        )
        return {
            "delivered_count": int(total["n"]),
            "delivered_cents": int(total["s"]),
            "today_count": int(today["n"]),
            "today_cents": int(today["s"]),
            "pending": int(pending["n"]),
            "paid_no_stock": int(waiting["n"]),
            "users": int(users["n"]),
            "mau": int(mau["n"]),
            "dau": int(dau["n"]),
            "blocked": self.blocked_total(),
            "low_stock": [dict(r) for r in low],
        }
