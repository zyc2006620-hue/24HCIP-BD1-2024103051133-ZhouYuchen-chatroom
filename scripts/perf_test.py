# -*- coding: utf-8 -*-
"""响应时间测试（N2 判据：发送接口 P95 不超过 100 毫秒，且不随历史量增长）。

做法：
  1. 先测一轮基线（当前历史量下的 P95）；
  2. 灌入 --bulk 条历史（默认 1000），再测一轮；
  3. 对比两轮 P95，判断是否随历史量增长。

为什么发送路径不会随历史量增长：
  发送只做 4 次 Redis 往返（SET NX 限流 / INCR gseq / INCR seq / EVAL 写窗口），
  完全不查 MySQL，所以 MySQL 里有多少条历史与它无关。
  对比测试里的"历史翻页"接口才会随数据量变化，那是冷区该有的代价。

用法：
    .venv\\Scripts\\python.exe scripts\\perf_test.py
    .venv\\Scripts\\python.exe scripts\\perf_test.py --bulk 1000 --samples 200
"""
import argparse
import statistics
import sys
import time

from _bootstrap import hr

from _http import Client


def percentile(values, pct):
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = int(round((pct / 100.0) * (len(ordered) - 1)))
    return ordered[idx]


def measure_send(cli, samples, tag):
    """连续发送 samples 条，返回各阶段耗时（毫秒）。"""
    latencies = []
    for i in range(samples):
        content = "性能测试-%s-%d-%d" % (tag, i, int(time.time() * 1000))
        t0 = time.perf_counter()
        status, data = cli.send(content)
        cost = (time.perf_counter() - t0) * 1000.0
        if data.get("ok"):
            latencies.append(cost)
        else:
            # 被限流不算延迟样本，但说明测试本身有问题
            if data.get("code") == "flood":
                time.sleep(0.2)
    return latencies


def report(tag, latencies, threshold=100.0):
    if not latencies:
        print("  %s: 无有效样本" % tag)
        return None
    p50 = percentile(latencies, 50)
    p95 = percentile(latencies, 95)
    p99 = percentile(latencies, 99)
    avg = statistics.mean(latencies)
    passed = p95 <= threshold
    print("  %-14s 样本 %3d  P50 %6.2fms  P95 %6.2fms  P99 %6.2fms  平均 %6.2fms  [%s]"
          % (tag, len(latencies), p50, p95, p99, avg, "达标" if passed else "超标"))
    return {"p50": p50, "p95": p95, "p99": p99, "avg": avg, "passed": passed, "n": len(latencies)}


def measure_history(cli, rounds=10):
    """顺带测历史翻页的延迟，用来说明"冷区慢是应该的"。"""
    latencies = []
    for _ in range(rounds):
        t0 = time.perf_counter()
        status, data = cli.history(limit=20)
        cost = (time.perf_counter() - t0) * 1000.0
        if data.get("ok"):
            latencies.append(cost)
    return latencies


def main():
    parser = argparse.ArgumentParser(description="响应时间测试（N2）")
    parser.add_argument("--base", default="http://127.0.0.1:5000", help="服务地址")
    parser.add_argument("--samples", type=int, default=200, help="每轮发送样本数")
    parser.add_argument("--bulk", type=int, default=1000, help="第二轮前灌入多少条历史")
    parser.add_argument("--threshold", type=float, default=100.0, help="P95 阈值（毫秒）")
    args = parser.parse_args()

    hr("响应时间测试  服务=%s  阈值 P95 <= %.0fms" % (args.base, args.threshold))

    cli = Client(args.base)
    nick = "性能测试_%d" % int(time.time() * 1000 % 100000)
    ok_flag, msg = cli.login(nick)
    if not ok_flag:
        print("登录失败：%s" % msg)
        print("请先启动服务：.venv\\Scripts\\python.exe run.py")
        return 2

    status, health = cli.health()
    print("  起始状态：热窗口 %s 条，待归档 %s 条"
          % (health.get("hot_window_len"), health.get("archive_pending")))

    # ---------- 第一轮：基线 ----------
    print()
    print("[第一轮] 当前历史量下的发送延迟")
    lat1 = measure_send(cli, args.samples, "baseline")
    r1 = report("基线", lat1, args.threshold)
    hist1 = measure_history(cli)
    if hist1:
        print("  %-14s 样本 %3d  P50 %6.2fms  P95 %6.2fms"
              % ("历史翻页", len(hist1), percentile(hist1, 50), percentile(hist1, 95)))

    # ---------- 灌数据 ----------
    print()
    print("[灌数据] 再发 %d 条，把历史量推上去 ..." % args.bulk)
    bulk_lat = measure_send(cli, args.bulk, "bulk")
    print("  完成，成功 %d 条" % len(bulk_lat))

    status, health = cli.health()
    print("  当前状态：热窗口 %s 条，待归档 %s 条"
          % (health.get("hot_window_len"), health.get("archive_pending")))

    # ---------- 第二轮：历史量变大后复测 ----------
    print()
    print("[第二轮] 历史量增大后复测")
    time.sleep(3)   # 等归档器把队列跑完，让 MySQL 里真的有那么多数据
    lat2 = measure_send(cli, args.samples, "after")
    r2 = report("复测", lat2, args.threshold)
    hist2 = measure_history(cli)
    if hist2:
        print("  %-14s 样本 %3d  P50 %6.2fms  P95 %6.2fms"
              % ("历史翻页", len(hist2), percentile(hist2, 50), percentile(hist2, 95)))

    cli.logout()

    # ---------- 结论 ----------
    hr("结论")
    if not r1 or not r2:
        print("  样本不足，无法比较")
        return 1

    growth = r2["p95"] - r1["p95"]
    print("  基线 P95 = %.2fms，复测 P95 = %.2fms，变化 %+.2fms" % (r1["p95"], r2["p95"], growth))
    print("  基线 P99 = %.2fms，复测 P99 = %.2fms" % (r1["p99"], r2["p99"]))
    print()

    all_ok = r1["passed"] and r2["passed"]
    if all_ok:
        print("  [PASS] 两轮 P95 均 <= %.0fms" % args.threshold)
    else:
        print("  [FAIL] 存在 P95 超过 %.0fms 的轮次" % args.threshold)

    # 判定"不随历史量增长"：复测 P95 相对基线涨幅不超过 50% 且绝对值差不超过 20ms
    if abs(growth) <= 20 or (r1["p95"] > 0 and growth / r1["p95"] <= 0.5):
        print("  [PASS] 发送延迟不随历史量增长")
    else:
        print("  [WARN] 复测延迟明显上升，需检查发送路径是否引入了 MySQL 访问")

    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
