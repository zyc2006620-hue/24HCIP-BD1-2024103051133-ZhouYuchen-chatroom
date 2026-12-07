# -*- coding: utf-8 -*-
"""聊天页面与 JSON 接口。

页面：GET /chat
接口：
  POST /api/send         发送消息（F4）
  GET  /api/messages     热窗口增量拉取（F3 / F7）
  GET  /api/history      历史翻页（F6）
  POST /api/heartbeat    心跳（F5）
  GET  /api/online       在线用户（F5）
  GET  /api/health       环境自检，答辩演示用
"""
from functools import wraps

from flask import Blueprint, jsonify, redirect, render_template, request, url_for

from config import config
from services import archiver, auth_service, history_service, message_service, presence_service
from views.auth_views import COOKIE_NAME, current_nickname

bp = Blueprint("chat", __name__)


def api_login_required(fn):
    """接口鉴权：未登录返回 401，前端据此跳回登录页（F2 判据）。"""
    @wraps(fn)
    def wrapper(*args, **kwargs):
        nick = current_nickname()
        if not nick:
            return jsonify({"ok": False, "code": 401, "message": "登录已失效，请重新登录"}), 401
        request.nickname = nick
        # 任何通过鉴权的请求都刷新活跃时间（F5：10 分钟无活动视为离线）
        presence_service.touch(nick)
        return fn(*args, **kwargs)
    return wrapper


# ---------------------------------------------------------------
# 页面
# ---------------------------------------------------------------
@bp.route("/chat", methods=["GET"])
def chat_page():
    nick = current_nickname()
    if not nick:
        # F2 判据：删除令牌后访问聊天室页应跳回登录页
        return redirect(url_for("auth.login_page"))

    presence_service.touch(nick)
    return render_template(
        "chat.html",
        nickname=nick,
        first_screen_size=config.FIRST_SCREEN_SIZE,
        message_max_len=config.MESSAGE_MAX_LEN,
        hot_window_size=config.HOT_WINDOW_SIZE,
        flood_window=config.FLOOD_WINDOW_SECONDS,
    )


# ---------------------------------------------------------------
# 接口
# ---------------------------------------------------------------
@bp.route("/api/send", methods=["POST"])
@api_login_required
def api_send():
    data = request.get_json(silent=True) or request.form
    content = data.get("content", "")
    result = message_service.send(request.nickname, content)

    if result["status"] != message_service.SEND_OK:
        return jsonify({
            "ok": False,
            "code": result["status"],
            "message": result["message"],
            "retry_after": result.get("retry_after"),
        }), 429 if result["status"] == message_service.SEND_FLOOD else 400

    return jsonify({"ok": True, "data": result["data"]})


@bp.route("/api/messages", methods=["GET"])
@api_login_required
def api_messages():
    """热窗口读取。

    不带 after_gseq  -> 首屏最近 N 条（F3）
    带 after_gseq    -> 增量（前端轮询）
    """
    after = request.args.get("after_gseq", type=int)
    if after is None:
        items = message_service.get_hot(config.FIRST_SCREEN_SIZE)
    else:
        items = message_service.get_after(after)

    return jsonify({
        "ok": True,
        "items": items,
        "window_len": message_service.hot_window_length(),
        "hot_window_size": config.HOT_WINDOW_SIZE,
    })


@bp.route("/api/history", methods=["GET"])
@api_login_required
def api_history():
    """历史翻页（F6）。

    游标二选一：
      before_id    —— MySQL 主键游标（指导书要求的按主键游标分页）
      before_gseq  —— 全局序号游标；热窗口消息尚未归档、没有主键，首跳用它
    都不传则从最新一条往前翻。
    """
    before_id = request.args.get("before_id", type=int)
    before_gseq = request.args.get("before_gseq", type=int)
    limit = request.args.get("limit", type=int) or config.HISTORY_PAGE_SIZE
    limit = max(1, min(limit, 100))

    try:
        items, has_more = history_service.page(
            before_id=before_id, before_gseq=before_gseq, limit=limit
        )
        min_id = history_service.oldest_id()
    except Exception as exc:
        # 数据流向 6：MySQL 不可用时历史不可查，但聊天继续
        return jsonify({
            "ok": False,
            "code": "history_unavailable",
            "message": "历史消息暂不可用（持久层异常）：%s" % exc,
        }), 503

    return jsonify({
        "ok": True,
        "items": items,
        "has_more": has_more,
        "oldest_id": min_id,
        "page_size": limit,
    })


@bp.route("/api/heartbeat", methods=["POST"])
@api_login_required
def api_heartbeat():
    return jsonify(presence_service.heartbeat(request.nickname))


@bp.route("/api/online", methods=["GET"])
@api_login_required
def api_online():
    return jsonify({
        "ok": True,
        "count": presence_service.online_count(),
        "items": presence_service.online_list(),
        "idle_seconds": config.ONLINE_IDLE_SECONDS,
    })


@bp.route("/api/health", methods=["GET"])
def api_health():
    """环境自检，不需要登录，方便答辩时现场演示。"""
    from store import mysql_pool, redis_client

    mysql_ok = mysql_pool.get_pool().ping() if mysql_pool._pool else False
    redis_ok = redis_client.ping()
    return jsonify({
        "ok": bool(mysql_ok and redis_ok),
        "mysql": mysql_ok,
        "redis": redis_ok,
        "archive_pending": archiver.pending_length(),
        "hot_window_len": message_service.hot_window_length() if redis_ok else -1,
        "config": config.as_public_dict(),
    })
