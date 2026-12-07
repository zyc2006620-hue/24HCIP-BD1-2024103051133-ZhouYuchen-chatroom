/* =========================================================
   项目一 · Redis 聊天室  前端脚本
   ---------------------------------------------------------
   只用原生 fetch + 定时器，不引入任何框架或 CDN。
   数据来源分工：
     首屏与增量   -> GET  /api/messages   （读 Redis 热窗口）
     历史翻页     -> GET  /api/history    （读 MySQL 冷区）
     发送         -> POST /api/send       （只写 Redis，异步归档）
     在线列表     -> GET  /api/online     （读 Redis 在线集合）
     心跳         -> POST /api/heartbeat  （刷新活跃时间）
   ========================================================= */
(function () {
  "use strict";

  var body = document.body;
  var myNick = body.dataset.nickname || "";
  var MAX_LEN = parseInt(body.dataset.maxLen || "500", 10);

  var $messages = document.getElementById("messages");
  var $empty = document.getElementById("messages-empty");
  var $composer = document.getElementById("composer");
  var $content = document.getElementById("content");
  var $len = document.getElementById("len");
  var $btnSend = document.getElementById("btn-send");
  var $btnHistory = document.getElementById("btn-history");
  var $historyHint = document.getElementById("history-hint");
  var $onlineNum = document.getElementById("online-num");
  var $onlineCount = document.getElementById("online-count");
  var $onlineList = document.getElementById("online-list");
  var $windowLen = document.getElementById("window-len");
  var $banner = document.getElementById("banner");

  var lastGseq = 0;        // 已展示的最大全局序号，增量拉取用
  var minGseq = null;      // 已展示的最小全局序号，历史翻页游标
  var seen = {};           // idem_key 去重，防止热窗口与历史页重叠
  var historyLoading = false;
  var historyExhausted = false;
  var pollTimer = null;

  // ---------------- 工具 ----------------
  function fmtTime(ms) {
    var d = new Date(ms);
    var p = function (n) { return n < 10 ? "0" + n : "" + n; };
    var today = new Date();
    var sameDay = d.toDateString() === today.toDateString();
    var hm = p(d.getHours()) + ":" + p(d.getMinutes());
    return sameDay ? hm : (p(d.getMonth() + 1) + "-" + p(d.getDate()) + " " + hm);
  }

  function showBanner(text, kind) {
    $banner.textContent = text;
    $banner.hidden = false;
    $banner.style.background = kind === "error" ? "#fdecea" : "#fff7e6";
    $banner.style.color = kind === "error" ? "#d93025" : "#b06000";
    $banner.style.borderBottomColor = kind === "error" ? "#f8d2ce" : "#ffe0a3";
  }

  function hideBanner() { $banner.hidden = true; }

  // 统一的请求封装：401 直接跳回登录页（F2 判据）
  function api(url, options) {
    options = options || {};
    options.headers = options.headers || {};
    if (options.body) options.headers["Content-Type"] = "application/json";
    return fetch(url, options).then(function (resp) {
      if (resp.status === 401) {
        window.location.href = "/login";
        return Promise.reject(new Error("unauthorized"));
      }
      return resp.json().then(function (data) {
        return { status: resp.status, data: data };
      });
    });
  }

  // ---------------- 渲染 ----------------
  function renderMessage(item, prepend) {
    if (seen[item.idem_key]) return null;
    seen[item.idem_key] = true;

    var wrap = document.createElement("div");
    wrap.className = "msg" + (item.nickname === myNick ? " msg-mine" : "");

    var head = document.createElement("div");
    head.className = "msg-head";
    var nick = document.createElement("span");
    nick.className = "msg-nick";
    nick.textContent = item.nickname;
    var time = document.createElement("span");
    time.textContent = fmtTime(item.ts);
    head.appendChild(nick);
    head.appendChild(time);

    var bodyEl = document.createElement("div");
    bodyEl.className = "msg-body";
    bodyEl.textContent = item.content;   // textContent 而非 innerHTML，天然防 XSS

    wrap.appendChild(head);
    wrap.appendChild(bodyEl);

    if (prepend) {
      $messages.insertBefore(wrap, $messages.firstChild);
    } else {
      $messages.appendChild(wrap);
    }
    return wrap;
  }

  function updateCursor(item) {
    var g = parseInt(item.gseq, 10) || 0;
    if (g > lastGseq) lastGseq = g;
    if (minGseq === null || g < minGseq) minGseq = g;
  }

  function refreshEmptyState() {
    var has = $messages.querySelector(".msg") !== null;
    $empty.style.display = has ? "none" : "block";
  }

  function scrollToBottom() {
    $messages.scrollTop = $messages.scrollHeight;
  }

  // ---------------- 首屏 ----------------
  function loadFirstScreen() {
    return api("/api/messages").then(function (res) {
      if (!res.data.ok) return;
      res.data.items.forEach(function (item) {
        renderMessage(item, false);
        updateCursor(item);
      });
      $windowLen.textContent = res.data.window_len;
      refreshEmptyState();
      scrollToBottom();
    });
  }

  // ---------------- 增量轮询 ----------------
  function pollMessages() {
    var url = "/api/messages?after_gseq=" + lastGseq;
    api(url).then(function (res) {
      if (!res.data.ok) return;
      $windowLen.textContent = res.data.window_len;
      if (!res.data.items.length) return;

      var nearBottom =
        $messages.scrollHeight - $messages.scrollTop - $messages.clientHeight < 80;

      res.data.items.forEach(function (item) {
        if (renderMessage(item, false)) updateCursor(item);
      });
      refreshEmptyState();
      if (nearBottom) scrollToBottom();
    }).catch(function () { /* 网络抖动忽略，下一轮再来 */ });
  }

  // ---------------- 历史翻页 ----------------
  function loadHistory() {
    if (historyLoading || historyExhausted) return;
    historyLoading = true;
    $btnHistory.disabled = true;
    $historyHint.textContent = "加载中…";

    // 首跳用 gseq（热窗口消息还没有 MySQL 主键），之后可以继续用 gseq
    var url = "/api/history?limit=20";
    if (minGseq !== null) url += "&before_gseq=" + minGseq;

    var prevHeight = $messages.scrollHeight;

    api(url).then(function (res) {
      if (!res.data.ok) {
        showBanner(res.data.message || "历史消息暂不可用", "error");
        $historyHint.textContent = "";
        return;
      }

      var items = res.data.items;
      if (!items.length) {
        historyExhausted = true;
        $historyHint.textContent = "已到最早一页，没有更早的消息了";
        $btnHistory.disabled = true;
        return;
      }

      // 倒序 prepend，保证插入后仍是时间正序
      var added = 0;
      for (var i = items.length - 1; i >= 0; i--) {
        if (renderMessage(items[i], true)) {
          added++;
          var g = parseInt(items[i].gseq, 10) || 0;
          if (minGseq === null || g < minGseq) minGseq = g;
        }
      }
      $historyHint.textContent = "本页 " + added + " 条";

      // 保持滚动位置不跳（顶部插入了内容）
      $messages.scrollTop = $messages.scrollHeight - prevHeight;

      if (!res.data.has_more) {
        historyExhausted = true;
        $btnHistory.disabled = true;
        $historyHint.textContent = "已到最早一页，没有更早的消息了";
      }
      refreshEmptyState();
    }).catch(function () {
      $historyHint.textContent = "";
    }).then(function () {
      historyLoading = false;
      if (!historyExhausted) $btnHistory.disabled = false;
    });
  }

  // ---------------- 发送 ----------------
  function sendMessage() {
    var text = $content.value.trim();
    if (!text) return;
    if (text.length > MAX_LEN) {
      showBanner("单条消息不超过 " + MAX_LEN + " 字", "error");
      return;
    }

    $btnSend.disabled = true;
    api("/api/send", {
      method: "POST",
      body: JSON.stringify({ content: text })
    }).then(function (res) {
      if (res.data.ok) {
        $content.value = "";
        $len.textContent = "0";
        hideBanner();
        pollMessages();
        return;
      }
      // 限流：把剩余秒数原样提示（F4 判据）
      if (res.data.code === "flood") {
        showBanner(res.data.message, "warn");
      } else {
        showBanner(res.data.message || "发送失败", "error");
      }
    }).catch(function () {
      showBanner("网络异常，请重试", "error");
    }).then(function () {
      $btnSend.disabled = false;
      $content.focus();
    });
  }

  // ---------------- 在线列表 ----------------
  function loadOnline() {
    api("/api/online").then(function (res) {
      if (!res.data.ok) return;
      var count = res.data.count;
      $onlineNum.textContent = count;
      $onlineCount.textContent = "在线 " + count + " 人";

      $onlineList.innerHTML = "";
      res.data.items.forEach(function (u) {
        var li = document.createElement("li");
        var dot = document.createElement("span");
        dot.className = "dot";
        var name = document.createElement("span");
        name.textContent = u.nickname;
        if (u.nickname === myNick) name.className = "me";
        li.appendChild(dot);
        li.appendChild(name);
        $onlineList.appendChild(li);
      });
    }).catch(function () {});
  }

  function heartbeat() {
    api("/api/heartbeat", { method: "POST" }).catch(function () {});
  }

  // ---------------- 事件绑定 ----------------
  $composer.addEventListener("submit", function (e) {
    e.preventDefault();
    sendMessage();
  });

  $content.addEventListener("input", function () {
    $len.textContent = $content.value.length;
  });

  $content.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendMessage();
    }
  });

  $btnHistory.addEventListener("click", loadHistory);

  // ---------------- 启动 ----------------
  loadFirstScreen().then(function () {
    loadOnline();
    pollTimer = setInterval(pollMessages, 2000);
    setInterval(loadOnline, 5000);
    setInterval(heartbeat, 30000);
    heartbeat();
  });

  window.addEventListener("beforeunload", function () {
    if (pollTimer) clearInterval(pollTimer);
  });
})();
