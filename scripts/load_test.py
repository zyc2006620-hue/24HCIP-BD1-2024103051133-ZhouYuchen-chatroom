# -*- coding: utf-8 -*-
"""并发正确性测试（N1 判据：10 线程乘 10 轮，结果写入报告）。

三个子测试：
  T1 并发登录同一昵称   —— 每轮 10 个线程同时登录，应恰好 1 个成功，账号表仅 1 行
  T2 并发发送相同内容   —— 同一令牌 10 个线程同时发同样内容，应恰好 1 个成功
  T3 并发发送不同内容   —— 10 线程发不同内容，应全部成功（验证没有误杀）
  T4 容量控制           —— 连发 300 条后，热窗口长度不超过 200（F7）

前置：服务已启动（run.py），MySQL / Redis 在线。

用法：
    .venv\\Scripts\\python.exe scripts\\load_test.py
    .venv\\Scripts\\python.exe scripts\\load_test.py --base http://127.0.0.1:5000
"""
import argparse
import sys
import threading
import time

from _bootstrap import hr, init_stores

from _http import Client

RESULTS = []


def record(name, passed, detail):
    RESULTS.append((name, passed, detail))
    print("  [%s] %-30s %s" % ("PASS" if passed else "FAIL", name, detail))


# ---------------------------------------------------------------
# T1 并发登录同一昵称
# ---------------------------------------------------------------
def test_concurrent_login(base_url, rounds=10, threads=10):
    hr("T1 并发登录同一昵称  (%d 线程 x %d 轮)" % (threads, rounds))
    per_round = []

    for rnd in range(1, rounds + 1):
        nickname = "并发测试_%d" % int(time.time() * 1000 % 100000)
        results = [None] * threads
        barrier = threading.Barrier(threads)

        def worker(idx):
            cli = Client(base_url)
            barrier.wait()                      # 尽量让 10 个请求同时发出
            ok_flag, _ = cli.login(nickname)
            results[idx] = (ok_flag, cli)

        ths = [threading.Thread(target=worker, args=(i,)) for i in range(threads)]
        for t in ths:
            t.start()
        for t in ths:
            t.join()

        successes = [c for (flag, c) in results if flag]
        per_round.append(len(successes))

        # 释放昵称，进入下一轮
        for cli in successes:
            cli.logout()

    all_one = all(n == 1 for n in per_round)
    record("每轮成功数", all_one, "各轮成功数 = %s" % per_round)

    # 账号表应只有 1 行（用同一个昵称查，逻辑上每轮昵称不同，这里只验证最后一轮）
    pool, _ = init_stores()
    with pool.cursor() as cur:
        cur.execute(
            "SELECT nickname, COUNT(*) AS c FROM account "
            "WHERE nickname LIKE '并发测试_%%' GROUP BY nickname HAVING c > 1"
        )
        dup = cur.fetchall()
    record("账号表无重复行", len(dup) == 0,
           "重复昵称组数 = %d" % len(dup) if dup else "所有昵称均只有 1 行")
    return all_one and not dup


# ---------------------------------------------------------------
# T2 / T3 并发发送
# ---------------------------------------------------------------
def test_concurrent_send(base_url, same_content, threads=10):
    label = "T2 并发发送相同内容" if same_content else "T3 并发发送不同内容"
    hr("%s  (%d 线程)" % (label, threads))

    cli = Client(base_url)
    nick = "发送测试_%d" % int(time.time() * 1000 % 100000)
    ok_flag, msg = cli.login(nick)
    if not ok_flag:
        record(label, False, "登录失败: %s" % msg)
        return False

    token_mark = int(time.time() * 1000)
    barrier = threading.Barrier(threads)
    outcomes = [None] * threads

    def worker(idx):
        c = Client(base_url)
        c.token = cli.token                     # 复用同一令牌，模拟同一用户并发点击
        barrier.wait()
        status, data = c.send("并发内容_%d" % (token_mark if same_content else token_mark + idx))
        outcomes[idx] = (status, data)

    ths = [threading.Thread(target=worker, args=(i,)) for i in range(threads)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()

    success = sum(1 for (st, d) in outcomes if d.get("ok"))
    flood = sum(1 for (st, d) in outcomes if d.get("code") == "flood")

    if same_content:
        passed = (success == 1 and flood == threads - 1)
        detail = "成功 %d 条，被限流 %d 条（期望 1 / %d）" % (success, flood, threads - 1)
    else:
        passed = (success == threads)
        detail = "成功 %d 条（期望 %d，不应误杀）" % (success, threads)

    record(label, passed, detail)
    cli.logout()
    return passed


# ---------------------------------------------------------------
# T4 容量控制
# ---------------------------------------------------------------
def test_hot_window_capacity(base_url, total=300):
    hr("T4 容量控制  (连发 %d 条后检查热窗口)" % total)

    cli = Client(base_url)
    nick = "容量测试_%d" % int(time.time() * 1000 % 100000)
    ok_flag, msg = cli.login(nick)
    if not ok_flag:
        record("容量控制", False, "登录失败: %s" % msg)
        return False

    sent = 0
    for i in range(total):
        status, data = cli.send("容量测试第 %d 条 %d" % (i, int(time.time() * 1000)))
        if data.get("ok"):
            sent += 1

    status, data = cli.messages()
    window_len = data.get("window_len", -1)
    limit = data.get("hot_window_size", 200)

    passed = window_len <= limit
    record("热窗口长度", passed, "连发 %d 条成功 %d 条，窗口长度 = %d（上限 %d）"
           % (total, sent, window_len, limit))

    # 历史仍可查（更早的消息只能从 MySQL 拿）
    status, data = cli.history(limit=20)
    record("更早消息可从 MySQL 查", bool(data.get("ok")) and len(data.get("items", [])) > 0,
           "历史接口返回 %d 条" % len(data.get("items", [])))

    cli.logout()
    return passed


# ---------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="并发正确性测试（N1）")
    parser.add_argument("--base", default="http://127.0.0.1:5000", help="服务地址")
    parser.add_argument("--rounds", type=int, default=10, help="登录测试轮数")
    parser.add_argument("--threads", type=int, default=10, help="每轮线程数")
    args = parser.parse_args()

    hr("并发正确性测试  服务=%s" % args.base)

    probe = Client(args.base)
    try:
        status, data = probe.health()
    except Exception as exc:
        print("无法连接服务：%s" % exc)
        print("请先在另一个终端运行：.venv\\Scripts\\python.exe run.py")
        return 2

    if not data.get("ok"):
        print("服务健康检查未通过：%s" % data)
        return 2
    print("服务健康检查通过：mysql=%s redis=%s" % (data.get("mysql"), data.get("redis")))

    test_concurrent_login(args.base, args.rounds, args.threads)
    test_concurrent_send(args.base, same_content=True, threads=args.threads)
    test_concurrent_send(args.base, same_content=False, threads=args.threads)
    test_hot_window_capacity(args.base, total=300)

    hr("汇总")
    passed = sum(1 for (_, p, _) in RESULTS if p)
    for name, p, detail in RESULTS:
        print("  [%s] %s" % ("PASS" if p else "FAIL", name))
    print()
    print("  %d / %d 通过" % (passed, len(RESULTS)))
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
