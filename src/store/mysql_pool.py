# -*- coding: utf-8 -*-
"""MySQL 连接池（权威持久层）。

为什么自己写而不用 DBUtils：项目只用得到"借一个连接、还一个连接"这一件事，
用 queue.LifoQueue 三十行就能实现，少一个依赖，答辩时也能逐行解释。

要点：
1. pymysql 的连接不是线程安全的，所以每个连接同时只能被一个线程持有；
2. autocommit=False，提交/回滚由 release() 统一处理，避免漏 commit；
3. MySQL 不可用时 acquire() 会抛异常，由上层服务捕获后走降级分支。
"""
import queue
import threading

import pymysql
from pymysql.cursors import DictCursor


class MySQLUnavailable(Exception):
    """MySQL 连不上时抛出，上层据此进入降级分支（F 系列的需求点）。"""


class MySQLPool(object):
    def __init__(self, pool_size=8, **connect_kwargs):
        self._size = max(1, int(pool_size))
        self._kwargs = dict(connect_kwargs)
        self._idle = queue.LifoQueue()   # 空闲连接，LIFO 让连接复用更集中
        self._created = 0
        self._lock = threading.Lock()

    # ---------------- 内部 ----------------
    def _connect(self):
        try:
            return pymysql.connect(cursorclass=DictCursor, autocommit=False, **self._kwargs)
        except Exception as exc:                       # 连接失败统一包装
            raise MySQLUnavailable("连接 MySQL 失败: %s" % exc)

    def acquire(self):
        """借出一个可用连接；池满且无空闲时最多等 5 秒。"""
        conn = None
        try:
            conn = self._idle.get_nowait()
        except queue.Empty:
            with self._lock:
                if self._created < self._size:
                    self._created += 1
                    conn = self._connect()
            if conn is None:
                try:
                    conn = self._idle.get(timeout=5)
                except queue.Empty:
                    raise MySQLUnavailable("MySQL 连接池已耗尽")
        # 空闲连接可能已被服务端断开，ping 一下自动重连
        try:
            conn.ping(reconnect=True)
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
            conn = self._connect()
        return conn

    def release(self, conn, ok=True):
        """归还连接；ok=True 提交，ok=False 回滚。异常一律吞掉，不能影响主流程。"""
        if conn is None:
            return
        try:
            if ok:
                conn.commit()
            else:
                conn.rollback()
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
            return
        self._idle.put(conn)

    # ---------------- 对外 ----------------
    def cursor(self):
        """上下文管理器：with pool.cursor() as cur: ...，正常退出自动 commit。"""
        pool = self

        class _Ctx(object):
            def __enter__(self):
                self.conn = pool.acquire()
                self.cur = self.conn.cursor()
                return self.cur

            def __exit__(self, exc_type, exc, tb):
                try:
                    self.cur.close()
                except Exception:
                    pass
                pool.release(self.conn, ok=(exc_type is None))
                return False  # 不吞异常

        return _Ctx()

    def ping(self):
        """健康检查，供 /api/health 使用。"""
        try:
            with self.cursor() as cur:
                cur.execute("SELECT 1 AS ok")
                return bool(cur.fetchone())
        except Exception:
            return False

    def close_all(self):
        while True:
            try:
                conn = self._idle.get_nowait()
            except queue.Empty:
                break
            try:
                conn.close()
            except Exception:
                pass
        with self._lock:
            self._created = 0


_pool = None


def init_pool(pool_size, **kwargs):
    global _pool
    _pool = MySQLPool(pool_size=pool_size, **kwargs)
    return _pool


def get_pool():
    if _pool is None:
        raise MySQLUnavailable("MySQL 连接池尚未初始化")
    return _pool


def ping():
    """模块级健康检查，与 redis_client.ping() 对称，供服务层调用。"""
    if _pool is None:
        return False
    return _pool.ping()
