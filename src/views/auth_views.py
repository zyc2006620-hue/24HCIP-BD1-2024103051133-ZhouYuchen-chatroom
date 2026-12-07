# -*- coding: utf-8 -*-
"""登录、登出与会话 Cookie 处理。

视图层职责（4.2 表）：页面渲染、Cookie 下发与读取、表单校验提示。
"""
from flask import Blueprint, current_app, make_response, redirect, render_template, request, url_for

from config import config
from services import auth_service

bp = Blueprint("auth", __name__)

COOKIE_NAME = "chat_token"


def current_nickname():
    """从 Cookie 取令牌并校验，返回昵称或 None。"""
    token = request.cookies.get(COOKIE_NAME)
    return auth_service.verify_token(token)


@bp.route("/", methods=["GET"])
def index():
    if current_nickname():
        return redirect(url_for("chat.chat_page"))
    return redirect(url_for("auth.login_page"))


@bp.route("/login", methods=["GET"])
def login_page():
    # 已登录就别重复登录
    if current_nickname():
        return redirect(url_for("chat.chat_page"))
    return render_template("login.html", nickname_max_len=config.NICKNAME_MAX_LEN)


@bp.route("/login", methods=["POST"])
def do_login():
    nickname = request.form.get("nickname", "")
    ip = request.headers.get("X-Forwarded-For", request.remote_addr or "").split(",")[0].strip()

    result = auth_service.login(nickname, ip=ip)
    if result["status"] not in (auth_service.OK, auth_service.DEGRADED):
        return render_template(
            "login.html",
            nickname_max_len=config.NICKNAME_MAX_LEN,
            error=result["message"],
            nickname=nickname,
        ), 400

    resp = make_response(redirect(url_for("chat.chat_page")))
    resp.set_cookie(
        COOKIE_NAME,
        result["token"],
        max_age=config.TOKEN_TTL_SECONDS,
        httponly=True,       # JS 读不到，降低 XSS 窃取风险
        samesite="Lax",
    )
    if result["degraded"]:
        # 降级提示随 Cookie 一起带过去，由聊天页顶部横幅展示
        resp.set_cookie("chat_degraded", "1", max_age=60, httponly=False, samesite="Lax")
    return resp


@bp.route("/logout", methods=["GET", "POST"])
def logout():
    nick = current_nickname()
    token = request.cookies.get(COOKIE_NAME)
    ip = request.headers.get("X-Forwarded-For", request.remote_addr or "").split(",")[0].strip()
    if nick:
        auth_service.logout(nick, token, ip=ip)

    resp = make_response(redirect(url_for("auth.login_page")))
    resp.delete_cookie(COOKIE_NAME)
    resp.delete_cookie("chat_degraded")
    return resp
