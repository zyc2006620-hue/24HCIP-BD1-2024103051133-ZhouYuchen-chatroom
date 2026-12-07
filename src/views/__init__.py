# -*- coding: utf-8 -*-
"""视图层：只做参数接收、Cookie 下发与页面渲染。

硬性约束 A1：视图层不得出现任何存储客户端调用 ——
所以这里不 import redis / pymysql，一切读写都经由 services。
"""
