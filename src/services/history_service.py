# -*- coding: utf-8 -*-
"""持久服务层：历史分页查询。

对应指导书数据流向 4（读历史消息）与 F6。

为什么历史翻页不能走缓存：
  热窗口只有最近 200 条，且会随新消息被 LTRIM 掉；历史是"只增不改的冷事实"，
  按主键游标翻页天然命中 idx（主键），成本与内存占用都远低于把全量历史塞进 Redis。
  这一点在 docs/数据架构说明.md 的「为什么不能只用 Redis」里展开。
"""
import json
import time

from config import config
from store import mysql_pool


def page(before_id=None, before_gseq=None, limit=None):
    """游标分页：取游标之前的最近 limit 条。

    返回 (items, has_more)，items 按时间正序（老 -> 新），便于前端追加到列表顶部。

    为什么有两种游标：
      - `id`      MySQL 主键游标，指导书要求的"按主键游标分页"，最常用；
      - `gseq`    全局消息序号游标。热窗口里的消息还没归档，**没有 MySQL 主键**，
                  所以前端第一次"加载更早"时只能用 gseq 作为游标，从热窗口最老
                  一条往前接着翻。这样既不重复也不遗漏（F6 判据）。
    两者都是"游标"而非 OFFSET：OFFSET 在深翻页时要扫描并丢弃前 N 行，
    而且期间有新消息插入会导致重复/漏行。
    """
    limit = limit or config.HISTORY_PAGE_SIZE
    pool = mysql_pool.get_pool()

    sql = ("SELECT id, idem_key, nickname, seq, gseq, content, sent_at "
           "FROM message ")
    args = []
    if before_id:
        sql += "WHERE id < %s "
        args.append(int(before_id))
    elif before_gseq:
        sql += "WHERE gseq < %s "
        args.append(int(before_gseq))
    # 多取一条用于判断还有没有更早的
    sql += "ORDER BY id DESC LIMIT %s"
    args.append(limit + 1)

    with pool.cursor() as cur:
        cur.execute(sql, args)
        rows = list(cur.fetchall())

    has_more = len(rows) > limit
    rows = rows[:limit]
    rows.reverse()  # 老 -> 新

    items = []
    for row in rows:
        sent_at = row["sent_at"]
        items.append({
            "id": int(row["id"]),
            "idem_key": row["idem_key"],
            "nickname": row["nickname"],
            "seq": int(row["seq"]),
            "gseq": int(row["gseq"]),
            "content": row["content"],
            "ts": int(sent_at.timestamp() * 1000) if sent_at else int(time.time() * 1000),
        })
    return items, has_more


def oldest_id():
    """最早一条消息的 id，用于前端判断"已到最早一页"。"""
    pool = mysql_pool.get_pool()
    with pool.cursor() as cur:
        cur.execute("SELECT MIN(id) AS min_id FROM message")
        row = cur.fetchone()
    return int(row["min_id"]) if row and row["min_id"] is not None else None


def total_count():
    """冷区总条数，对账用。"""
    pool = mysql_pool.get_pool()
    with pool.cursor() as cur:
        cur.execute("SELECT COUNT(*) AS c FROM message")
        return int(cur.fetchone()["c"])
