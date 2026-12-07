# -*- coding: utf-8 -*-
"""健康检查服务。

为什么单独抽出来：`/api/health` 早期实现直接写在视图里，import 了
`store.mysql_pool` 与 `store.redis_client`，还访问了 `mysql_pool._pool` 这个私有属性。
这违反了硬性约束 A1（视图层不得出现任何存储客户端调用），也让视图层和存储层耦在一起。

把探测逻辑放到服务层后，视图只负责把结果序列化成 JSON。
"""
from config import config
from services import archiver, message_service
from store import mysql_pool, redis_client


def check():
    """返回两个存储的连通状态与关键运行指标。"""
    mysql_ok = mysql_pool.ping()
    redis_ok = redis_client.ping()

    return {
        "ok": bool(mysql_ok and redis_ok),
        "mysql": mysql_ok,
        "redis": redis_ok,
        "archive_pending": archiver.pending_length() if redis_ok else -1,
        "hot_window_len": message_service.hot_window_length() if redis_ok else -1,
        "config": config.as_public_dict(),
    }
