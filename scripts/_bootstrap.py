# -*- coding: utf-8 -*-
"""脚本公共引导：把 src 加入 sys.path，并初始化存储连接。

所有 scripts/ 下的脚本都先 import 这个模块，
避免每个脚本重复写路径拼装与连接初始化。
"""
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(PROJECT_ROOT, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from config import config  # noqa: E402
from store import mysql_pool, redis_client  # noqa: E402


def init_stores():
    """按 .env 建立 MySQL 连接池与 Redis 客户端。"""
    mysql_pool.init_pool(config.MYSQL_POOL_SIZE, **config.MYSQL)
    redis_client.init_client(**config.REDIS)
    return mysql_pool.get_pool(), redis_client.get_client()


def hr(title=""):
    print("-" * 66)
    if title:
        print(title)
        print("-" * 66)


def ok(label, detail=""):
    print("  [ OK ] %-26s %s" % (label, detail))


def fail(label, detail=""):
    print("  [FAIL] %-26s %s" % (label, detail))


def warn(label, detail=""):
    print("  [WARN] %-26s %s" % (label, detail))
