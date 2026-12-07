# -*- coding: utf-8 -*-
"""实时服务层：登录、昵称占位、令牌签发与校验、登录审计。

对应指导书数据流向 1（登录）与 F1 / F2。

职责边界（4.2 表）：
  实时服务层 —— 昵称占位、令牌签发与校验；不落库
  持久服务层 —— 账号落库、登录审计
本模块同时调用两层，但每一步的归属写得很清楚，注释里都标了。
"""
import time
import uuid

import keys
from config import config
from store import mysql_pool, redis_client

# 登录结果码
OK = "ok"
NICKNAME_INVALID = "nickname_invalid"
NICKNAME_TAKEN = "nickname_taken"
DEGRADED = "degraded"


def validate_nickname(nickname):
    """F1：昵称 1~32 位字符，去掉首尾空白后不允许为空，不允许控制字符。"""
    if nickname is None:
        return None, "昵称不能为空"
    nick = nickname.strip()
    if not (1 <= len(nick) <= config.NICKNAME_MAX_LEN):
        return None, "昵称长度需在 1~%d 个字符之间" % config.NICKNAME_MAX_LEN
    if any(ord(ch) < 32 or ch == "\x7f" for ch in nick):
        return None, "昵称不能包含控制字符"
    return nick, None


def login(nickname, ip=""):
    """登录。返回 dict：{status, token, nickname, degraded, message}

    并发正确性（F1 判据：并发 10 次登录同一昵称，仅 1 次成功、账号表仅 1 行）
    靠的是第 1 步那条 Lua：SISMEMBER 判定 + SADD 占位 + SET 令牌在 Redis 单线程内
    一次性完成，即硬性约束 A2「判断加写入必须单条命令」。
    绝不能拆成 `if nick not in online: online.add(nick)` 再单独写令牌，
    那样并发下会有两个线程同时通过判定。
    """
    nick, err = validate_nickname(nickname)
    if err:
        return {"status": NICKNAME_INVALID, "message": err}

    r = redis_client.get_client()

    # ---------- 第 1 步：在线占位 + 令牌签发（一条 Lua，实时服务层）----------
    # 判定"昵称是否已被占用"、占用、写令牌必须在同一条命令里完成，
    # 否则并发下会出现两个线程同时登录成功（见 SCRIPT_LOGIN 的注释）。
    token = uuid.uuid4().hex
    ttl = config.TOKEN_TTL_SECONDS
    try:
        acquired = int(redis_client.scripts()["login"](
            keys=[keys.ONLINE, keys.token_of(nick)],
            args=[nick, token, ttl, keys.PREFIX + ":token:"],
        ))
    except Exception as exc:
        raise RuntimeError("Redis 不可用，无法登录: %s" % exc)

    if acquired == 0:
        return {"status": NICKNAME_TAKEN, "message": "该昵称正在使用中，请换一个"}

    try:
        # ---------- 第 2 步：昵称注册集合镜像（可重建，不作判定依据）----------
        r.sadd(keys.NICK_USED, nick)
        r.hset(keys.ACTIVE, nick, int(time.time()))
        degraded = False
        degrade_reason = ""
        try:
            _persist_login(nick, ip)
        except mysql_pool.MySQLUnavailable as exc:
            # 数据流向 6 的降级分支：MySQL 不可用时"降级放行"，
            # 唯一性由 Redis 在线集合临时保证，页面明确提示。
            degraded = True
            degrade_reason = "持久层不可用，已降级放行（账号未落库）：%s" % exc

        return {
            "status": DEGRADED if degraded else OK,
            "token": token,
            "nickname": nick,
            "degraded": degraded,
            "message": degrade_reason or "登录成功",
        }
    except Exception:
        # 任何一步失败都要把在线占位退掉，否则昵称被永久占用
        try:
            r.srem(keys.ONLINE, nick)
            r.hdel(keys.ACTIVE, nick)
            if token:
                r.delete(keys.token(token), keys.token_of(nick))
        except Exception:
            pass
        raise


def _persist_login(nick, ip):
    """账号落库 + 登录审计。MySQL 不可用时抛 MySQLUnavailable 给上层降级。"""
    pool = mysql_pool.get_pool()
    with pool.cursor() as cur:
        # INSERT IGNORE 依赖 uk_nickname 唯一索引：账号表永远只有 1 行
        cur.execute(
            "INSERT IGNORE INTO account (nickname, status, last_login_at) "
            "VALUES (%s, 1, NOW(3))",
            (nick,),
        )
        created = cur.rowcount == 1
        if not created:
            cur.execute(
                "UPDATE account SET last_login_at = NOW(3) WHERE nickname = %s",
                (nick,),
            )
        cur.execute(
            "INSERT INTO audit_log (nickname, action, ip) VALUES (%s, 'login', %s)",
            (nick, ip[:45]),
        )
    return created


def verify_token(token):
    """校验令牌并续期。返回昵称，失败返回 None。

    F2：30 分钟无操作需重新登录。每次请求把 TTL 刷回 1800 秒，
    所以"无操作"= 连续 30 分钟没有发过请求。
    """
    if not token:
        return None
    r = redis_client.get_client()
    try:
        nick = r.get(keys.token(token))
        if not nick:
            return None
        # GET 之后必须续期，否则用户在用也会被踢下线
        redis_client.scripts()["touch"](keys=[keys.token(token)],
                                        args=[config.TOKEN_TTL_SECONDS])
        r.expire(keys.token_of(nick), config.TOKEN_TTL_SECONDS)
        r.hset(keys.ACTIVE, nick, int(time.time()))
        return nick
    except Exception:
        return None


def logout(nickname, token, ip=""):
    """登出：清理实时状态 + 写审计。对应数据流向 5。"""
    r = redis_client.get_client()
    try:
        if token:
            r.delete(keys.token(token))
        r.delete(keys.token_of(nickname))
        r.srem(keys.ONLINE, nickname)
        r.hdel(keys.ACTIVE, nickname)
    except Exception:
        pass

    degraded = False
    try:
        pool = mysql_pool.get_pool()
        with pool.cursor() as cur:
            cur.execute(
                "INSERT INTO audit_log (nickname, action, ip) VALUES (%s, 'logout', %s)",
                (nickname, ip[:45]),
            )
    except Exception:
        degraded = True
    return {"status": "ok", "degraded": degraded}
