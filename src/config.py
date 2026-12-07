# -*- coding: utf-8 -*-
"""配置层。

只做一件事：把环境变量读成强类型配置对象。
不引入 python-dotenv，避免多一个第三方依赖——自带的 .env 解析器足够用，
也让"配置从哪来"在答辩时一眼能说清。
"""
import os

# 项目根目录 = src 的上一级
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_dotenv(path):
    """极简 .env 解析：KEY=VALUE，# 开头为注释，已存在的环境变量不覆盖。"""
    if not os.path.exists(path):
        return False
    with open(path, "r", encoding="utf-8") as fp:
        for raw in fp:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            # setdefault：命令行里显式 export 的变量优先级更高
            os.environ.setdefault(key, value)
    return True


def _str(key, default=""):
    return os.environ.get(key, default)


def _int(key, default):
    try:
        return int(os.environ.get(key, default))
    except (TypeError, ValueError):
        return default


def _bool(key, default=False):
    return str(os.environ.get(key, str(default))).strip().lower() in ("1", "true", "yes", "on")


class Config(object):
    """全局配置。业务参数与指导书的需求编号一一对应，便于验收对照。"""

    def __init__(self):
        load_dotenv(os.path.join(BASE_DIR, ".env"))

        # ---------- MySQL：权威持久层 ----------
        self.MYSQL = dict(
            host=_str("MYSQL_HOST", "127.0.0.1"),
            port=_int("MYSQL_PORT", 3306),
            user=_str("MYSQL_USER", "root"),
            password=_str("MYSQL_PASSWORD", ""),
            database=_str("MYSQL_DB", "chatroom"),
            charset="utf8mb4",
            connect_timeout=3,
        )
        self.MYSQL_POOL_SIZE = _int("MYSQL_POOL_SIZE", 8)

        # ---------- Redis：实时缓存与状态层 ----------
        self.REDIS = dict(
            host=_str("REDIS_HOST", "127.0.0.1"),
            port=_int("REDIS_PORT", 6379),
            db=_int("REDIS_DB", 0),
            decode_responses=True,
            socket_connect_timeout=3,
            socket_timeout=3,
            health_check_interval=30,
        )
        self.REDIS_PREFIX = _str("REDIS_PREFIX", "chat")

        # ---------- Flask ----------
        self.SECRET_KEY = _str("SECRET_KEY", "dev-only-insecure-key")
        self.HOST = _str("HOST", "127.0.0.1")
        self.PORT = _int("PORT", 5000)
        self.DEBUG = _bool("DEBUG", False)

        # ---------- 业务参数 ----------
        self.NICKNAME_MAX_LEN = _int("NICKNAME_MAX_LEN", 32)          # F1
        self.MESSAGE_MAX_LEN = _int("MESSAGE_MAX_LEN", 500)           # F4
        self.FLOOD_WINDOW_SECONDS = _int("FLOOD_WINDOW_SECONDS", 120)  # F4
        self.HOT_WINDOW_SIZE = _int("HOT_WINDOW_SIZE", 200)           # F7
        self.FIRST_SCREEN_SIZE = _int("FIRST_SCREEN_SIZE", 20)        # F3
        self.HISTORY_PAGE_SIZE = _int("HISTORY_PAGE_SIZE", 20)        # F6
        self.TOKEN_TTL_SECONDS = _int("TOKEN_TTL_SECONDS", 1800)      # F2
        self.ONLINE_IDLE_SECONDS = _int("ONLINE_IDLE_SECONDS", 600)   # F5

        # ---------- 后台任务 ----------
        self.ARCHIVE_BATCH_SIZE = _int("ARCHIVE_BATCH_SIZE", 200)     # N3
        self.ARCHIVE_INTERVAL_SECONDS = _int("ARCHIVE_INTERVAL_SECONDS", 1)
        self.CLEANUP_INTERVAL_SECONDS = _int("CLEANUP_INTERVAL_SECONDS", 30)

    def as_public_dict(self):
        """供 /api/health 展示，绝不包含口令。"""
        return {
            "mysql": "%s:%s/%s" % (self.MYSQL["host"], self.MYSQL["port"], self.MYSQL["database"]),
            "redis": "%s:%s/%s" % (self.REDIS["host"], self.REDIS["port"], self.REDIS["db"]),
            "prefix": self.REDIS_PREFIX,
            "hot_window_size": self.HOT_WINDOW_SIZE,
            "flood_window_seconds": self.FLOOD_WINDOW_SECONDS,
            "token_ttl_seconds": self.TOKEN_TTL_SECONDS,
            "online_idle_seconds": self.ONLINE_IDLE_SECONDS,
        }


config = Config()
