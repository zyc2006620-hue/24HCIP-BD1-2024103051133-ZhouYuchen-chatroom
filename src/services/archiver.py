# -*- coding: utf-8 -*-
"""归档机制：把 Redis 里新增的消息批量、幂等地写入 MySQL。

对应指导书 4.2 表「归档机制」一栏与数据流向 2 的"归档时机"。

三条硬要求：
  1. **批量**：一次取 ARCHIVE_BATCH_SIZE 条，用 executemany 落库，避免一条一次往返；
  2. **幂等**：靠 message 表的 uk_idem 唯一索引 + INSERT IGNORE，重复归档被静默丢弃；
  3. **不改热窗口**：只消费 archive:pending 队列，绝不碰 hot:msgs 的内容。

故障处理（5.4「归档中断」）：MySQL 不可用时**不删除** pending 中的条目，
下一轮重试；连续失败时指数退避，避免 MySQL 挂掉后刷屏式重连。
"""
import datetime
import json
import threading
import time

import keys
from config import config
from store import mysql_pool, redis_client

_stop_event = threading.Event()
_thread = None

# 连续失败次数 -> 退避秒数（上限 30 秒）
_backoff = 0


def _to_datetime(ms):
    return datetime.datetime.fromtimestamp(ms / 1000.0)


def archive_once(batch_size=None):
    """执行一轮归档。返回统计 dict。"""
    global _backoff
    batch_size = batch_size or config.ARCHIVE_BATCH_SIZE
    r = redis_client.get_client()

    raw = r.lrange(keys.ARCHIVE_PENDING, 0, batch_size - 1)
    if not raw:
        _backoff = 0
        return {"read": 0, "inserted": 0, "duplicated": 0, "pending": 0}

    payloads = []
    for chunk in raw:
        try:
            payloads.append(json.loads(chunk))
        except ValueError:
            # 坏数据直接跳过（它仍会在 LTRIM 时被移出队列）
            continue

    rows = [
        (
            p["idem_key"],
            p["nickname"],
            int(p["seq"]),
            int(p["gseq"]),
            p["content"],
            _to_datetime(int(p["ts"])),
        )
        for p in payloads
    ]

    pool = mysql_pool.get_pool()
    try:
        with pool.cursor() as cur:
            cur.executemany(
                "INSERT IGNORE INTO message "
                "(idem_key, nickname, seq, gseq, content, sent_at) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                rows,
            )
            inserted = cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
    except Exception:
        # MySQL 不可用：保留 pending，退避后重试
        _backoff = min(_backoff + 1, 5)
        raise

    # 落库成功后才从队列里移除（先写后删，宁可重放也不丢）
    r.ltrim(keys.ARCHIVE_PENDING, len(raw), -1)
    _backoff = 0

    return {
        "read": len(raw),
        "inserted": inserted,
        "duplicated": len(raw) - inserted,
        "pending": int(r.llen(keys.ARCHIVE_PENDING)),
    }


def pending_length():
    try:
        return int(redis_client.get_client().llen(keys.ARCHIVE_PENDING))
    except Exception:
        return -1


# ---------------------------------------------------------------
# 后台线程
# ---------------------------------------------------------------
def _loop(interval):
    while not _stop_event.is_set():
        try:
            archive_once()
        except Exception:
            # 失败不打印堆栈刷屏，退避时间由 _backoff 控制
            pass
        wait = interval * (2 ** _backoff if _backoff else 1)
        _stop_event.wait(min(wait, 30))


def start_background(interval=None):
    """启动归档线程（daemon，主进程退出即结束）。"""
    global _thread
    if _thread is not None and _thread.is_alive():
        return _thread
    interval = interval or config.ARCHIVE_INTERVAL_SECONDS
    _stop_event.clear()
    _thread = threading.Thread(target=_loop, args=(interval,), name="archiver", daemon=True)
    _thread.start()
    return _thread


def stop_background():
    _stop_event.set()
    if _thread is not None:
        _thread.join(timeout=3)


def flush_all(max_rounds=1000):
    """把 pending 一次性排空（脚本与测试用）。"""
    total = 0
    for _ in range(max_rounds):
        stat = archive_once()
        total += stat["inserted"]
        if stat["read"] == 0:
            break
    return total
