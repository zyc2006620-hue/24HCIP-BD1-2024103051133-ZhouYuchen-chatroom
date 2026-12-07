# -*- coding: utf-8 -*-
"""极简 HTTP 客户端（不依赖 requests，全部用标准库）。

压测与并发脚本需要精确控制"不跟随重定向"和"手动带 Cookie"，
urllib 默认行为不合适，所以单独包一层。
"""
import json
import urllib.error
import urllib.parse
import urllib.request


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """登录成功返回 302，失败返回 400 —— 必须能区分，所以禁止自动跟随。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Client(object):
    def __init__(self, base_url):
        self.base_url = base_url.rstrip("/")
        self.token = None
        self.nickname = None
        self._opener = urllib.request.build_opener(_NoRedirect)

    # ---------------- 底层 ----------------
    def request(self, path, form=None, json_body=None, method=None, timeout=15):
        url = self.base_url + path
        headers = {}
        body = None

        if json_body is not None:
            body = json.dumps(json_body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        elif form is not None:
            body = urllib.parse.urlencode(form).encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded"

        if self.token:
            headers["Cookie"] = "chat_token=" + self.token

        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            resp = self._opener.open(req, timeout=timeout)
            return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), exc.read()

    def request_json(self, path, json_body=None, method=None):
        status, headers, raw = self.request(path, json_body=json_body, method=method)
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            data = {"raw": raw.decode("utf-8", "ignore")[:200]}
        return status, data

    # ---------------- 业务 ----------------
    def login(self, nickname):
        """返回 (成功与否, 说明)。成功时把令牌记在实例上。"""
        status, headers, raw = self.request("/login", form={"nickname": nickname})
        if status in (301, 302, 303):
            cookie = headers.get("Set-Cookie", "")
            for part in cookie.split(";"):
                part = part.strip()
                if part.startswith("chat_token="):
                    self.token = part.split("=", 1)[1]
                    self.nickname = nickname
                    return True, "ok"
            return False, "302 但没拿到令牌"
        return False, "HTTP %d" % status

    def send(self, content):
        return self.request_json("/api/send", json_body={"content": content}, method="POST")

    def messages(self, after_gseq=None):
        path = "/api/messages"
        if after_gseq is not None:
            path += "?after_gseq=%d" % after_gseq
        return self.request_json(path)

    def history(self, before_gseq=None, before_id=None, limit=20):
        params = ["limit=%d" % limit]
        if before_gseq is not None:
            params.append("before_gseq=%d" % before_gseq)
        if before_id is not None:
            params.append("before_id=%d" % before_id)
        return self.request_json("/api/history?" + "&".join(params))

    def online(self):
        return self.request_json("/api/online")

    def logout(self):
        status, headers, raw = self.request("/logout")
        self.token = None
        return status

    def health(self):
        return self.request_json("/api/health")
