# -*- coding: utf-8 -*-
"""Redis 清空后的重建脚本（对应 5.4「Redis 被清空」与 N4 可恢复性）。

重建范围（严格按 5.2 表里"能否重建"一列）：
  能重建：
    chat:nick:used   <- account 表全量昵称
    chat:hot:msgs    <- message 表最近 200 条
    chat:seq:{nick}  <- message 表按昵称 MAX(seq)
    chat:gseq        <- message 表 MAX(gseq)
  不重建（属易失状态，丢了就丢）：
    chat:online / chat:active / chat:token:* / chat:flood:* / chat:archive:pending

用法（项目根目录）：
    .venv\\Scripts\\python.exe scripts\\rebuild_cache.py           # 直接重建
    .venv\\Scripts\\python.exe scripts\\rebuild_cache.py --dry-run # 只看会做什么
    .venv\\Scripts\\python.exe scripts\\rebuild_cache.py --verify  # 重建后对账，差异非 0 则退出码 1
"""
import argparse
import json
import sys

from _bootstrap import fail, hr, init_stores, ok, warn

import keys
from config import config

RECONCILE_LIMIT = 200


def clear_rebuildable(r):
    """只删"能重建"的那几类 key，保留会话与在线状态。"""
    r.delete(keys.HOT_MSGS, keys.NICK_USED, keys.GSEQ)
    deleted_seq = 0
    for key in r.scan_iter(match=keys.PREFIX + ":seq:*", count=500):
        r.delete(key)
        deleted_seq += 1
    return deleted_seq


def rebuild_nick_used(r, pool):
    """昵称集合 <- account 表全量。"""
    with pool.cursor() as cur:
        cur.execute("SELECT nickname FROM account")
        nicks = [row["nickname"] for row in cur.fetchall()]
    if nicks:
        r.sadd(keys.NICK_USED, *nicks)
    return len(nicks)


def rebuild_hot_window(r, pool):
    """热窗口 <- message 表最近 HOT_WINDOW_SIZE 条，头新尾旧。"""
    with pool.cursor() as cur:
        cur.execute(
            "SELECT idem_key, nickname, seq, gseq, content, sent_at "
            "FROM message ORDER BY id DESC LIMIT %s",
            (config.HOT_WINDOW_SIZE,),
        )
        rows = list(cur.fetchall())

    if not rows:
        return 0

    rows.reverse()  # 老 -> 新，逐条 LPUSH 后最新落在头部
    pipe = r.pipeline(transaction=True)
    for row in rows:
        sent_at = row["sent_at"]
        payload = {
            "idem_key": row["idem_key"],
            "nickname": row["nickname"],
            "seq": int(row["seq"]),
            "gseq": int(row["gseq"]),
            "content": row["content"],
            "ts": int(sent_at.timestamp() * 1000) if sent_at else 0,
        }
        pipe.lpush(keys.HOT_MSGS, json.dumps(payload, ensure_ascii=False))
    pipe.ltrim(keys.HOT_MSGS, 0, config.HOT_WINDOW_SIZE - 1)
    pipe.execute()
    return len(rows)


def rebuild_sequences(r, pool):
    """seq:{nick} <- MAX(seq)；gseq <- MAX(gseq)。"""
    with pool.cursor() as cur:
        cur.execute(
            "SELECT nickname, MAX(seq) AS max_seq FROM message GROUP BY nickname"
        )
        per_nick = list(cur.fetchall())
        cur.execute("SELECT MAX(gseq) AS max_gseq FROM message")
        row = cur.fetchone()
        max_gseq = int(row["max_gseq"]) if row and row["max_gseq"] is not None else 0

    if per_nick:
        pipe = r.pipeline(transaction=True)
        for item in per_nick:
            pipe.set(keys.seq(item["nickname"]), int(item["max_seq"]))
        pipe.execute()

    if max_gseq:
        r.set(keys.GSEQ, max_gseq)

    return len(per_nick), max_gseq


def reconcile(r, pool, limit=RECONCILE_LIMIT):
    """对账：Redis 热窗口 vs MySQL 最近 limit 条，返回差异条数。

    判据（5.4）：重建后与 MySQL 比对差异为 0。
    """
    with pool.cursor() as cur:
        cur.execute(
            "SELECT idem_key, nickname, content FROM message "
            "ORDER BY id DESC LIMIT %s",
            (limit,),
        )
        db_rows = {row["idem_key"]: row for row in cur.fetchall()}

    raw = r.lrange(keys.HOT_MSGS, 0, limit - 1)
    cache_rows = {}
    for chunk in raw:
        try:
            item = json.loads(chunk)
        except ValueError:
            continue
        cache_rows[item["idem_key"]] = item

    only_cache = set(cache_rows) - set(db_rows)
    only_db = set(db_rows) - set(cache_rows)
    content_diff = 0
    for idem in set(cache_rows) & set(db_rows):
        if cache_rows[idem]["content"] != db_rows[idem]["content"]:
            content_diff += 1

    total_diff = len(only_cache) + len(only_db) + content_diff
    return {
        "cache_count": len(cache_rows),
        "db_count": len(db_rows),
        "only_in_cache": len(only_cache),
        "only_in_db": len(only_db),
        "content_diff": content_diff,
        "total_diff": total_diff,
    }


def main():
    parser = argparse.ArgumentParser(description="Redis 清空后的重建与对账")
    parser.add_argument("--dry-run", action="store_true", help="只统计，不写入")
    parser.add_argument("--verify", action="store_true", help="重建后对账，差异非 0 退出码 1")
    parser.add_argument("--limit", type=int, default=RECONCILE_LIMIT, help="对账条数")
    args = parser.parse_args()

    hr("Redis 重建脚本  (prefix=%s)" % config.REDIS_PREFIX)
    pool, r = init_stores()

    # ---------- 重建前状态 ----------
    before_hot = r.llen(keys.HOT_MSGS)
    before_nick = r.scard(keys.NICK_USED)
    print("重建前: hot:msgs=%d  nick:used=%d" % (before_hot, before_nick))

    if args.dry_run:
        with pool.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS c FROM account")
            acc = cur.fetchone()["c"]
            cur.execute("SELECT COUNT(*) AS c FROM message")
            msg = cur.fetchone()["c"]
        print("将从 MySQL 重建: nick:used <- %d 个昵称, hot:msgs <- 最近 %d 条 (共 %d 条)"
              % (acc, min(msg, config.HOT_WINDOW_SIZE), msg))
        return 0

    # ---------- 执行重建 ----------
    hr("1. 清空可重建的 key")
    seq_deleted = clear_rebuildable(r)
    ok("已删除", "hot:msgs / nick:used / gseq / seq:* (%d 个)" % seq_deleted)

    hr("2. 从 MySQL 重建")
    n_nick = rebuild_nick_used(r, pool)
    ok("nick:used", "%d 个昵称" % n_nick)

    n_hot = rebuild_hot_window(r, pool)
    ok("hot:msgs", "%d 条（上限 %d）" % (n_hot, config.HOT_WINDOW_SIZE))

    n_seq, max_gseq = rebuild_sequences(r, pool)
    ok("seq / gseq", "%d 个昵称的 seq, gseq=%d" % (n_seq, max_gseq))

    # ---------- 对账 ----------
    hr("3. 对账：Redis 热窗口 vs MySQL 最近 %d 条" % args.limit)
    diff = reconcile(r, pool, args.limit)
    print("  Redis 侧: %d 条" % diff["cache_count"])
    print("  MySQL 侧: %d 条" % diff["db_count"])
    print("  仅在 Redis: %d" % diff["only_in_cache"])
    print("  仅在 MySQL: %d" % diff["only_in_db"])
    print("  内容不一致: %d" % diff["content_diff"])

    if diff["total_diff"] == 0:
        ok("差异", "0 条  ——  N4 判据达成")
        return 0

    fail("差异", "%d 条" % diff["total_diff"])
    if args.verify:
        return 1
    warn("提示", "热窗口里可能存在尚未归档的消息，稍等归档器跑完再重试")
    return 0


if __name__ == "__main__":
    sys.exit(main())
