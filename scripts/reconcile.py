# -*- coding: utf-8 -*-
"""两库对账脚本（对应 5.4 与 N3 落地时延）。

回答三个问题：
  1. 发出去多少条？        -> chat:stat:sent
  2. 落库多少条？          -> message 表 COUNT(*)
  3. 还有多少在队列里？    -> chat:archive:pending 长度
  三者应满足：stat:sent = message_count + pending_len

用法：
    .venv\\Scripts\\python.exe scripts\\reconcile.py
    .venv\\Scripts\\python.exe scripts\\reconcile.py --wait 5   # 先等 5 秒让归档跑完
"""
import argparse
import sys
import time

from _bootstrap import fail, hr, init_stores, ok, warn

import keys
from config import config
from services import archiver


def collect(r, pool):
    sent = r.get(keys.STAT_SENT)
    sent = int(sent) if sent else 0
    pending = int(r.llen(keys.ARCHIVE_PENDING))
    hot = int(r.llen(keys.HOT_MSGS))

    with pool.cursor() as cur:
        cur.execute("SELECT COUNT(*) AS c FROM message")
        db_count = int(cur.fetchone()["c"])
        cur.execute("SELECT MAX(sent_at) AS m FROM message")
        row = cur.fetchone()
        last_sent_at = row["m"] if row else None

    return {
        "sent": sent,
        "pending": pending,
        "hot": hot,
        "db_count": db_count,
        "last_sent_at": last_sent_at,
    }


def main():
    parser = argparse.ArgumentParser(description="两库对账")
    parser.add_argument("--wait", type=int, default=0, help="先等待 N 秒，让归档器把队列跑完")
    parser.add_argument("--flush", action="store_true", help="先把 pending 强制排空再对账")
    args = parser.parse_args()

    hr("两库对账  (prefix=%s)" % config.REDIS_PREFIX)
    pool, r = init_stores()

    if args.wait:
        print("等待 %d 秒让归档器跑完 ..." % args.wait)
        time.sleep(args.wait)

    if args.flush:
        flushed = archiver.flush_all()
        print("强制排空 pending，本次落库 %d 条" % flushed)

    stat = collect(r, pool)

    print("  发送计数 stat:sent      : %d" % stat["sent"])
    print("  待归档 archive:pending  : %d" % stat["pending"])
    print("  热窗口 hot:msgs         : %d  (上限 %d)" % (stat["hot"], config.HOT_WINDOW_SIZE))
    print("  已落库 message 行数     : %d" % stat["db_count"])
    print("  最后落库时间            : %s" % (stat["last_sent_at"] or "-"))
    print()

    expected = stat["db_count"] + stat["pending"]
    diff = stat["sent"] - expected

    # stat:sent 在 Redis 被清空后会归零，此时这个等式天然不成立，
    # 属于"Redis 清空"这一故障场景，不算错误。
    if stat["sent"] == 0 and stat["db_count"] > 0:
        warn("stat:sent 为 0", "Redis 被清空过，发送计数已丢失（属可丢弃数据）")
        ok("落库条数", "%d 条（冷区事实完整）" % stat["db_count"])
        return 0

    if diff == 0:
        ok("等式校验", "stat:sent = 落库数 + 待归档数  (%d = %d + %d)"
           % (stat["sent"], stat["db_count"], stat["pending"]))
        return 0

    if diff < 0:
        # 落库数比发送数还多：说明 Redis 清空后计数器归零过，或数据库被直接灌了种子数据
        warn("等式不成立", "落库数多于发送数（%d），可能是 Redis 清空过或执行过 02_seed.sql" % diff)
        return 0

    fail("等式不成立", "差额 %d 条，说明有消息在归档链路中丢失" % diff)
    return 1


if __name__ == "__main__":
    sys.exit(main())
