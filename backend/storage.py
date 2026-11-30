# 存储层：数据存在哪儿、怎么存进去、怎么取出来。
# 实现从 SQLite 换成了 PostgreSQL，但外面看到的函数名和参数一个字没变。
#
# 迁过来改了三处 SQLite 才有的写法：
#   1. 占位符 ? → %s（psycopg 不认问号）
#   2. INTEGER PRIMARY KEY AUTOINCREMENT → GENERATED ALWAYS AS IDENTITY
#   3. 时间从「文本」变成 timestamptz，排序不再靠字符串比较
import os
from datetime import datetime

import psycopg
from psycopg.rows import dict_row

# 连接串放环境变量里，密码不进代码、不进 Git。
# 注意：不能在模块顶层读——main.py 里 load_dotenv() 是在 import 之后才调用的，
# 顶层读到的是空值。所以每次用时现读。
DEFAULT_DSN = "postgresql:///prim_web"   # 走 unix socket + peer 认证，仅限本机同用户


def get_conn():
    """开一个连接。每次用完立刻关，不留长连接池（访问量就这么点）。"""
    dsn = os.getenv("DATABASE_URL") or DEFAULT_DSN
    # timezone=UTC：timestamptz 取出来统一带 +00:00，和不带库的 Python 时间一致，
    # 否则同一个时刻会一会儿 +00:00、一会儿 +08:00（前端能认，但看着别扭）。
    return psycopg.connect(dsn, row_factory=dict_row, options="-c timezone=UTC")


def init_db():
    """启动时调用：确保表、索引都在。已存在就跳过。"""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("""
            CREATE TABLE IF NOT EXISTS history (
                id         INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                session_id TEXT NOT NULL,
                text       TEXT NOT NULL,
                score      DOUBLE PRECISION NOT NULL,
                label      TEXT NOT NULL,
                pinyin     TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """)
            # 先按会话筛，再按时间倒序排：索引也照这个顺序建
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_history_session_created "
                "ON history (session_id, created_at DESC)"
            )


def save_record(session_id, record):
    """插入一条，并盖上这个会话的记号。值一律走 %s 占位，不拼字符串。"""
    created_at = datetime.fromisoformat(record["createdAt"])   # 带 +00:00 的 ISO 串
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO history (session_id, text, score, label, pinyin, created_at)"
                " VALUES (%s, %s, %s, %s, %s, %s)",
                [session_id, record["text"], record["score"],
                 record["label"], record["pinyin"], created_at],
            )


def get_history(session_id, limit):
    """只取这个会话自己的记录，最近的在前，最多 limit 条。

    SELECT 里用 AS "createdAt" 把列名译回旧名字，前端拿到的 JSON 字段没变。
    session_id 不往外给——它在 cookie 里是 httponly 的，没必要再从响应里漏一份。
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT id, text, score, label, pinyin, created_at AS "createdAt"'
                " FROM history WHERE session_id = %s"
                " ORDER BY created_at DESC LIMIT %s",
                [session_id, limit],
            )
            return cur.fetchall()      # 已经是 list[dict]，不用再转
