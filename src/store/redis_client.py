# -*- coding: utf-8 -*-
"""Redis 客户端（实时缓存与状态层）。

redis-py 的 ConnectionPool 本身就是线程安全的，这里只做单例管理，
外加两个项目里反复用到的 Lua 脚本：
  - 热窗口写入：LPUSH + LTRIM 必须原子，否则并发下长度会突破 200（F7）
  - 令牌续期：GET + EXPIRE 合成一条，避免令牌在续期瞬间失效
"""
import redis

_client = None


def init_client(**kwargs):
    global _client
    pool = redis.ConnectionPool(max_connections=32, **kwargs)
    _client = redis.Redis(connection_pool=pool)
    return _client


def get_client():
    if _client is None:
        raise RuntimeError("Redis 客户端尚未初始化")
    return _client


# ---------------------------------------------------------------
# Lua 脚本：热窗口原子写入 + 控长 + 投递待归档队列 + 计数
#
# 为什么必须是一条脚本：LPUSH 与 LTRIM 分开执行时，并发下窗口长度会瞬间
# 超过 200（F7 判据）；而"写热窗口"和"投递待归档队列"分开执行时，中间进程
# 被杀就会出现"消息在热窗口里但永远不会落库"的丢失窗口。
# 合成一条 EVAL 后，这两处风险同时消失。
#
# KEYS[1]=hot:msgs  KEYS[2]=archive:pending  KEYS[3]=stat:sent
# ARGV[1]=消息 JSON  ARGV[2]=热窗口上限
# ---------------------------------------------------------------
SCRIPT_PUSH_HOT = """
local n = redis.call('LPUSH', KEYS[1], ARGV[1])
redis.call('LTRIM', KEYS[1], 0, tonumber(ARGV[2]) - 1)
redis.call('RPUSH', KEYS[2], ARGV[1])
redis.call('INCR', KEYS[3])
return redis.call('LLEN', KEYS[1])
"""

# ---------------------------------------------------------------
# Lua 脚本：读热窗口并顺便续期（用于令牌校验后的活跃刷新）
# ---------------------------------------------------------------
SCRIPT_TOUCH = """
if redis.call('EXISTS', KEYS[1]) == 1 then
  redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1]))
  return 1
end
return 0
"""

# ---------------------------------------------------------------
# Lua 脚本：昵称在线占位 + 令牌签发（一条命令完成，硬性约束 A2）
#
# 为什么必须合成一条：登录要做"判断昵称是否已被在线占用 + 占用 + 写令牌"三件事。
# 拆成多条命令时会出现这个竞态 —— A 的 SADD 已经成功但令牌还没写进去，
# B 看到 online 里有 A 却查不到 A 的令牌，就把 A 误判成"僵尸占位"并抢走，
# 结果并发 10 次登录会有 2 个成功（N1 判据直接不达标）。
# 合成一条 EVAL 后，判定与写入在 Redis 单线程内一次性完成，不可能被打断。
#
# KEYS[1] = online 集合
# KEYS[2] = token:of:{nick}
# ARGV[1] = 昵称
# ARGV[2] = 新令牌
# ARGV[3] = 令牌有效期（秒）
# ARGV[4] = 令牌 key 前缀（如 chat:token:）
#
# 返回 1 = 占位成功，0 = 昵称正在使用中
# ---------------------------------------------------------------
SCRIPT_LOGIN = """
if redis.call('SISMEMBER', KEYS[1], ARGV[1]) == 1 then
  local cur = redis.call('GET', KEYS[2])
  if cur and redis.call('EXISTS', ARGV[4] .. cur) == 1 then
    return 0
  end
  redis.call('SREM', KEYS[1], ARGV[1])
end
redis.call('SADD', KEYS[1], ARGV[1])
redis.call('SET', ARGV[4] .. ARGV[2], ARGV[1], 'EX', tonumber(ARGV[3]))
redis.call('SET', KEYS[2], ARGV[2], 'EX', tonumber(ARGV[3]))
return 1
"""

_scripts = {}


def scripts():
    """惰性注册脚本，保证只 EVALSHA 一次。"""
    if not _scripts:
        cli = get_client()
        _scripts["push_hot"] = cli.register_script(SCRIPT_PUSH_HOT)
        _scripts["touch"] = cli.register_script(SCRIPT_TOUCH)
        _scripts["login"] = cli.register_script(SCRIPT_LOGIN)
    return _scripts


def ping():
    try:
        return bool(get_client().ping())
    except Exception:
        return False


def close():
    global _client
    if _client is not None:
        try:
            _client.close()
        except Exception:
            pass
        _client = None
