# -*- coding: utf-8 -*-
"""实时服务层：在线用户与心跳。

对应指导书数据流向 5（在线用户与登出）与 F5。

在线状态属于"易失状态"，丢了可以丢弃 —— 所以只放 Redis，绝不落 MySQL。
"""
import time

import keys
from config import config
from store import redis_client


def touch(nickname):
    """刷新活跃时间。任何通过鉴权的请求都会调用，一条 HSET 即可。"""
    try:
        redis_client.get_client().hset(keys.ACTIVE, nickname, int(time.time()))
    except Exception:
        pass


def heartbeat(nickname):
    """前端定时心跳，与 touch 同义，单独开一个入口便于统计。"""
    touch(nickname)
    return {"status": "ok", "online": online_count()}


def online_count():
    try:
        return int(redis_client.get_client().scard(keys.ONLINE))
    except Exception:
        return 0


def online_list():
    """在线昵称列表，按最近活跃时间倒序。"""
    r = redis_client.get_client()
    try:
        members = r.smembers(keys.ONLINE)
        if not members:
            return []
        active = r.hgetall(keys.ACTIVE) or {}
        items = []
        for nick in members:
            ts = active.get(nick)
            items.append({
                "nickname": nick,
                "last_active": int(ts) if ts else 0,
            })
        items.sort(key=lambda x: x["last_active"], reverse=True)
        return items
    except Exception:
        return []


def cleanup_idle():
    """清理超时在线用户：10 分钟无活动视为离线（F5）。

    同时清理两类"僵尸"：
      1) active 里超过 ONLINE_IDLE_SECONDS 没更新的 -> 下线
      2) online 里存在但令牌已消失的（令牌过期或进程被杀）-> 下线
    返回被清理的昵称列表。
    """
    r = redis_client.get_client()
    now = int(time.time())
    idle_limit = config.ONLINE_IDLE_SECONDS
    removed = []

    try:
        active = r.hgetall(keys.ACTIVE) or {}
        for nick, ts_raw in active.items():
            try:
                ts = int(ts_raw)
            except (TypeError, ValueError):
                ts = 0
            if now - ts > idle_limit:
                r.srem(keys.ONLINE, nick)
                r.hdel(keys.ACTIVE, nick)
                r.delete(keys.token_of(nick))
                removed.append(nick)

        for nick in (r.smembers(keys.ONLINE) or set()):
            if not r.exists(keys.token_of(nick)):
                r.srem(keys.ONLINE, nick)
                r.hdel(keys.ACTIVE, nick)
                removed.append(nick)
    except Exception:
        pass

    return removed


def rebuild_online_from_tokens():
    """从现存令牌恢复在线集合。

    只用于故障恢复场景：Redis 里 online 集合丢了但 token 还在（例如误删 key）。
    正常流程不会调用。
    """
    r = redis_client.get_client()
    restored = []
    for key in r.scan_iter(match=keys.PREFIX + ":token:*", count=200):
        if ":of:" in key:
            continue
        nick = r.get(key)
        if nick:
            r.sadd(keys.ONLINE, nick)
            r.hset(keys.ACTIVE, nick, int(time.time()))
            restored.append(nick)
    return restored
