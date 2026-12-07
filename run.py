# -*- coding: utf-8 -*-
"""启动入口。

用法（项目根目录）：
    .venv\\Scripts\\python.exe run.py

把 src 加入 sys.path，这样 src 内部的模块可以互相用绝对导入
（import keys / from services import ...），代码更好读，也便于脚本复用。
"""
import os
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(BASE_DIR, "src"))

from config import config          # noqa: E402
from app import create_app         # noqa: E402

app = create_app()

if __name__ == "__main__":
    print("=" * 62)
    print(" Redis 聊天室  (MySQL 权威持久层 + Redis 实时状态层)")
    print("-" * 62)
    print(" MySQL : %s:%s/%s" % (config.MYSQL["host"], config.MYSQL["port"], config.MYSQL["database"]))
    print(" Redis : %s:%s db=%s prefix=%s"
          % (config.REDIS["host"], config.REDIS["port"], config.REDIS["db"], config.REDIS_PREFIX))
    print(" 热窗口: %d 条    限流窗口: %d 秒    令牌: %d 秒"
          % (config.HOT_WINDOW_SIZE, config.FLOOD_WINDOW_SECONDS, config.TOKEN_TTL_SECONDS))
    print("-" * 62)
    print(" 浏览器打开: http://%s:%s/" % (config.HOST, config.PORT))
    print("=" * 62)
    app.run(host=config.HOST, port=config.PORT, debug=config.DEBUG, threaded=True)
