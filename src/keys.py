# -*- coding: utf-8 -*-
"""Redis key 登记表。

指导书 5.2 要求：Redis 至少六类 key，命名可自定但**必须统一前缀并在文档中登记**。
所有 key 只允许从这里生成，禁止在业务代码里拼字符串——
这样 `grep -rn "chat:"` 能一次查清全项目用到的 key，答辩时也好讲。
"""
from config import config

PREFIX = config.REDIS_PREFIX

# ---------------------------------------------------------------
# 固定 key（不带参数）
# ---------------------------------------------------------------
# 昵称注册集合（SET）——昵称去重的镜像，可从 account 表全量重建
NICK_USED = PREFIX + ":nick:used"
# 热消息窗口（LIST）——最近 N 条消息，头新尾旧
HOT_MSGS = PREFIX + ":hot:msgs"
# 在线集合（SET）——当前在线昵称，靠定时清理
ONLINE = PREFIX + ":online"
# 活跃时间映射（HASH）——昵称 -> 最近活跃 Unix 秒，靠定时清理
ACTIVE = PREFIX + ":active"
# 全局消息序号（STRING）——INCR 分配，热窗口增量拉取用
GSEQ = PREFIX + ":gseq"
# 待归档队列（LIST）——已写热窗口、尚未落 MySQL 的消息
ARCHIVE_PENDING = PREFIX + ":archive:pending"
# 发送总数计数器（STRING）——对账用：发送数 vs 落库数
STAT_SENT = PREFIX + ":stat:sent"


# ---------------------------------------------------------------
# 带参数的 key
# ---------------------------------------------------------------
def token(tok):
    """会话令牌（STRING）-> 昵称。必须有过期时间（F2）。"""
    return "%s:token:%s" % (PREFIX, tok)


def token_of(nickname):
    """昵称（STRING）-> 当前令牌。登出与超时清理时反查用。"""
    return "%s:token:of:%s" % (PREFIX, nickname)


def flood(nickname, content_hash):
    """刷屏限制标记（STRING）。key 内含内容指纹，SET NX EX 一条命令完成判定+写入（A2）。"""
    return "%s:flood:%s:%s" % (PREFIX, nickname, content_hash)


def seq(nickname):
    """该昵称内的消息序号（STRING）——对应 message.seq 与 (nickname, seq) 复合索引。"""
    return "%s:seq:%s" % (PREFIX, nickname)


# ---------------------------------------------------------------
# 文档用：key 清单（docs/数据架构说明.md 与 README 引用同一份）
# ---------------------------------------------------------------
KEY_CATALOG = [
    ("nick:used",          "SET",    "昵称原子去重 / 已注册昵称镜像", "不过期",        "能，从 account 表全量重建"),
    ("token:{token}",      "STRING", "登录态校验（token -> 昵称）",   "TOKEN_TTL=1800s", "不能，需重新登录"),
    ("token:of:{nick}",    "STRING", "昵称 -> 当前 token，反查用",     "TOKEN_TTL=1800s", "不能，需重新登录"),
    ("hot:msgs",           "LIST",   "最近消息顺序读写，头新尾旧",     "靠 LTRIM 控长，不设过期", "能，从 message 表最近 200 条重建"),
    ("online",             "SET",    "在线人数与成员判断",            "靠定时清理",     "不能，属易失状态"),
    ("active",             "HASH",   "昵称 -> 最近活跃时间",          "靠定时清理",     "不能，属易失状态"),
    ("flood:{nick}:{hash}","STRING", "重复内容判定（含内容指纹）",     "120s",          "不需要"),
    ("seq:{nick}",         "STRING", "昵称内消息序号",                "不过期",         "能，从 MAX(seq) 重建"),
    ("gseq",               "STRING", "全局消息序号",                  "不过期",         "能，从 MAX(gseq) 重建"),
    ("archive:pending",    "LIST",   "待归档队列，未落库的消息",       "靠 LTRIM 消费",  "不能，丢了即丢消息（见报告丢失窗口）"),
    ("stat:sent",          "STRING", "累计发送数，对账基准",           "不过期",         "不能，Redis 清空后归零"),
]
