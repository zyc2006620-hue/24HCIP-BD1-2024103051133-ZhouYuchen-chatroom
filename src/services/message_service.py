# -*- coding: utf-8 -*-
"""实时服务层：发送消息、限流、热窗口读写。

对应指导书数据流向 2（发送消息）、3（读热消息）与 F3 / F4 / F7。

发送路径完全不碰 MySQL —— 这是"写后异步落库（Write-Behind）"的核心，
也是 N2「发送接口 P95 不超过 100ms，且不随历史量增长」能成立的原因：
路径上只有 4 次 Redis 往返，与 MySQL 里已有多少条历史无关。
"""
import hashlib
import json
import threading
import time
import uuid

import keys
from config import config
from store import mysql_pool, redis_client

# 回填热窗口时防止并发重复回填（单体单进程，进程内锁足够）
_backfill_lock = threading.Lock()

SEND_OK = "ok"
SEND_TOO_LONG = "too_long"
SEND_EMPTY = "empty"
SEND_FLOOD = "flood"


def _content_hash(content):
    """内容指纹，用于刷屏限制标记的 key 后缀。"""
    return hashlib.sha1(content.encode("utf-8")).hexdigest()[:16]


def send(nickname, content):
    """发送一条消息。

    返回 dict：
        status   ok / empty / too_long / flood
        message  给用户看的提示
        data     成功时的消息体
        retry_after  被限流时剩余秒数（F4 要求提示剩余秒数）

    执行顺序（数据流向 2 要求交代）：
        1. 内容校验
        2. 限流判定（单条 SET NX EX，即 A2 的"判断加写入合一"）
        3. 分配序号（seq / gseq）
        4. 原子写入：热窗口 + 控长 + 待归档队列 + 计数（一条 Lua）
        5. 立即返回成功 —— 此时消息还在内存里，尚未落 MySQL
    """
    if content is None:
        return {"status": SEND_EMPTY, "message": "消息内容不能为空"}

    text = content.strip()
    if not text:
        return {"status": SEND_EMPTY, "message": "消息内容不能为空"}
    if len(text) > config.MESSAGE_MAX_LEN:
        return {
            "status": SEND_TOO_LONG,
            "message": "单条消息不超过 %d 字，当前 %d 字"
                       % (config.MESSAGE_MAX_LEN, len(text)),
        }

    r = redis_client.get_client()

    # ---------- 2. 限流：一条 SET NX EX 完成"判断 + 写入"（硬性约束 A2）----------
    flood_key = keys.flood(nickname, _content_hash(text))
    acquired = r.set(flood_key, "1", nx=True, ex=config.FLOOD_WINDOW_SECONDS)
    if acquired is None:
        # key 已存在 => 该昵称在窗口内发过同样内容
        ttl = r.ttl(flood_key)
        remain = ttl if isinstance(ttl, int) and ttl > 0 else config.FLOOD_WINDOW_SECONDS
        return {
            "status": SEND_FLOOD,
            "message": "相同内容发送过于频繁，请 %d 秒后再试" % remain,
            "retry_after": remain,
        }

    # ---------- 3. 分配序号 ----------
    # 两条 INCR 与后面的写入不在同一脚本里，所以进程崩溃时可能跳号；
    # 跳号不影响正确性（幂等靠 idem_key，不靠序号连续）。
    gseq = r.incr(keys.GSEQ)
    seq = r.incr(keys.seq(nickname))

    payload = {
        "idem_key": uuid.uuid4().hex,          # 幂等键，与 MySQL uk_idem 共用同一值
        "nickname": nickname,
        "seq": int(seq),
        "gseq": int(gseq),
        "content": text,
        "ts": int(time.time() * 1000),         # 毫秒时间戳
    }

    # ---------- 4. 原子写入热窗口 + 待归档队列 ----------
    try:
        window_len = redis_client.scripts()["push_hot"](
            keys=[keys.HOT_MSGS, keys.ARCHIVE_PENDING, keys.STAT_SENT],
            args=[json.dumps(payload, ensure_ascii=False), config.HOT_WINDOW_SIZE],
        )
    except Exception:
        # 写入失败要把限流标记撤掉，否则用户 120 秒内连重试都做不了
        try:
            r.delete(flood_key)
        except Exception:
            pass
        raise

    payload["window_len"] = int(window_len)
    return {"status": SEND_OK, "message": "发送成功", "data": payload}


# ---------------------------------------------------------------
# 读热消息（数据流向 3）
# ---------------------------------------------------------------
def _row_to_payload(row):
    """MySQL 行 -> 与 Redis 热窗口同构的消息体。"""
    sent_at = row["sent_at"]
    ts = int(sent_at.timestamp() * 1000) if sent_at else int(time.time() * 1000)
    return {
        "idem_key": row["idem_key"],
        "nickname": row["nickname"],
        "seq": int(row["seq"]),
        "gseq": int(row["gseq"]),
        "content": row["content"],
        "ts": ts,
    }


def ensure_hot_loaded():
    """热窗口为空时回源 MySQL 回填。返回回填条数。

    5.3 明确：回填只允许写最近 200 条，不得把全量历史灌回内存。
    这里 LIMIT 取 HOT_WINDOW_SIZE，从最老一条开始 LPUSH，
    使最新一条落在头部，与实时写入的顺序一致。
    """
    r = redis_client.get_client()
    if r.llen(keys.HOT_MSGS) > 0:
        return 0

    with _backfill_lock:
        # 双重检查：等锁期间可能已被别的请求回填
        if r.llen(keys.HOT_MSGS) > 0:
            return 0

        rows = []
        try:
            pool = mysql_pool.get_pool()
            with pool.cursor() as cur:
                cur.execute(
                    "SELECT idem_key, nickname, seq, gseq, content, sent_at "
                    "FROM message ORDER BY id DESC LIMIT %s",
                    (config.HOT_WINDOW_SIZE,),
                )
                rows = list(cur.fetchall())
        except Exception:
            # MySQL 也不可用：只能返回空窗口，页面提示历史不可用
            return 0

        if not rows:
            return 0

        rows.reverse()  # 老 -> 新，逐个 LPUSH 后最新在头部
        pipe = r.pipeline(transaction=True)
        for row in rows:
            pipe.lpush(keys.HOT_MSGS, json.dumps(_row_to_payload(row), ensure_ascii=False))
        pipe.ltrim(keys.HOT_MSGS, 0, config.HOT_WINDOW_SIZE - 1)
        pipe.execute()

        # 关键：序号计数器必须跟着回填一起恢复。
        # 否则 Redis 被清空后 gseq 从 1 重新开始，新消息会拿到与历史重复的序号，
        # 前端的增量拉取（after_gseq）就会漏消息或乱序。
        max_gseq = max(int(row["gseq"]) for row in rows)
        cur_gseq = r.get(keys.GSEQ)
        if cur_gseq is None or int(cur_gseq) < max_gseq:
            r.set(keys.GSEQ, max_gseq)

        # 同理恢复各昵称的 seq（仅在缺失时补，不覆盖更大的值）
        pipe = r.pipeline(transaction=False)
        for row in rows:
            pipe.setnx(keys.seq(row["nickname"]), int(row["seq"]))
        pipe.execute()

        return len(rows)


def get_hot(limit=None):
    """读热窗口，返回按时间正序（老 -> 新）的消息列表。"""
    limit = limit or config.FIRST_SCREEN_SIZE
    ensure_hot_loaded()
    r = redis_client.get_client()
    raw = r.lrange(keys.HOT_MSGS, 0, limit - 1)
    items = []
    for chunk in raw:
        try:
            items.append(json.loads(chunk))
        except ValueError:
            continue
    items.reverse()  # 存储是头新尾旧，展示要老 -> 新
    return items


def get_after(last_gseq, limit=None):
    """增量拉取：取 gseq 大于 last_gseq 的消息（前端 2 秒轮询用）。

    热窗口只有 200 条，所以最坏情况下要扫 200 个元素，成本恒定。
    """
    limit = limit or config.FIRST_SCREEN_SIZE
    ensure_hot_loaded()
    r = redis_client.get_client()
    raw = r.lrange(keys.HOT_MSGS, 0, config.HOT_WINDOW_SIZE - 1)
    items = []
    for chunk in raw:
        try:
            item = json.loads(chunk)
        except ValueError:
            continue
        if int(item.get("gseq", 0)) > last_gseq:
            items.append(item)
    items.sort(key=lambda x: x.get("gseq", 0))
    return items[-limit:] if len(items) > limit else items


def hot_window_length():
    """F7 判据用：当前热窗口长度，必须不超过 HOT_WINDOW_SIZE。"""
    return int(redis_client.get_client().llen(keys.HOT_MSGS))
