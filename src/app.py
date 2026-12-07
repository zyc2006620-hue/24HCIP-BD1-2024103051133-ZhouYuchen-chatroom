# -*- coding: utf-8 -*-
"""Flask 应用工厂。

分层单体的装配点：
  视图层（views）  ->  服务层（services）  ->  存储层（store）
后台还有两条常驻线程：归档器（Redis -> MySQL）与在线清理器（超时下线）。
"""
import os
import threading

from flask import Flask

from config import config
from services import archiver, presence_service
from store import mysql_pool, redis_client

_cleanup_stop = threading.Event()
_cleanup_thread = None


def _cleanup_loop(interval):
    """定时把 10 分钟无活动的用户踢下线（F5）。"""
    while not _cleanup_stop.is_set():
        try:
            presence_service.cleanup_idle()
        except Exception:
            pass
        _cleanup_stop.wait(interval)


def create_app(start_background=True):
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config["SECRET_KEY"] = config.SECRET_KEY
    app.config["JSON_AS_ASCII"] = False
    app.json.ensure_ascii = False

    # ---------- 存储层初始化 ----------
    mysql_pool.init_pool(config.MYSQL_POOL_SIZE, **config.MYSQL)
    redis_client.init_client(**config.REDIS)

    # ---------- 路由 ----------
    from views.auth_views import bp as auth_bp
    from views.chat_views import bp as chat_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(chat_bp)

    # ---------- 后台线程 ----------
    # 注意：Flask 的 debug 模式会起两个进程，只有子进程该起线程
    if start_background and os.environ.get("WERKZEUG_RUN_MAIN") in (None, "true"):
        archiver.start_background(config.ARCHIVE_INTERVAL_SECONDS)
        _start_cleanup(config.CLEANUP_INTERVAL_SECONDS)

    return app


def _start_cleanup(interval):
    global _cleanup_thread
    if _cleanup_thread is not None and _cleanup_thread.is_alive():
        return
    _cleanup_stop.clear()
    _cleanup_thread = threading.Thread(
        target=_cleanup_loop, args=(interval,), name="presence-cleanup", daemon=True
    )
    _cleanup_thread.start()


def shutdown():
    """优雅停止后台线程（测试与脚本复用）。"""
    archiver.stop_background()
    _cleanup_stop.set()
    if _cleanup_thread is not None:
        _cleanup_thread.join(timeout=3)
