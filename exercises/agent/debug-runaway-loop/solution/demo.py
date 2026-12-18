"""INC-2026-0419 生产事故回放器（已提供，无需修改）。

运行：python3 demo.py

将依次回放 1 个健康基线场景 + 4 个事故复现场景（覆盖全部 3 类生产缺陷），
并打印 PASS/FAIL 状态表与核心指标（步数、Token、故障现象）。
"""

from __future__ import annotations

import re
from typing import Dict, List, Tuple

from fake_llm import (
    ReactiveOpsLLM,
    ScriptedLLM,
    build_giant_log,
    final_answer,
    request_tools,
    tool_call,
)
from runtime import (
    BudgetExceededError,
    LoopDetectedError,
    RuntimeConfig,
    StepLimitExceeded,
    run_agent,
)

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def make_query_orders():
    def query_orders(date: str) -> str:
        if not DATE_RE.match(date):
            raise ValueError(f"invalid date format: expected YYYY-MM-DD, got {date!r}")
        return f"date={date} orders_total=1240 orders_failed=37 top_error=GATEWAY_TIMEOUT"

    return query_orders


def make_get_service_health():
    def get_service_health(service: str) -> str:
        return (
            f"service={service} status=DEGRADED p99_ms=2840 error_rate=18.4% "
            "pods_ready=6/6 db_pool_waiters=412 cpu_pct=61% mem_pct=73% "
            "recent_deploys=none region=cn-east tier=critical"
        )

    return get_service_health


def replay_baseline() -> Tuple[str, bool, str]:
    llm = ScriptedLLM([
        request_tools(tool_call("c1", "get_service_health", {"service": "orders-api"})),
        final_answer("orders-api 当前处于 DEGRADED 状态，错误率 18.4%。"),
    ])
    tools = {"get_service_health": make_get_service_health()}
    try:
        res = run_agent(llm, tools, "检查 orders-api 当前健康状态")
        ok = res.steps == 2 and "DEGRADED" in res.final_text
        return ("Baseline  健康基线排障", ok, f"steps={res.steps}, tokens={res.total_tokens}")
    except Exception as exc:
        return ("Baseline  健康基线排障", False, f"意外异常: {type(exc).__name__}: {exc}")


def replay_incident_1() -> Tuple[str, bool, str]:
    llm = ReactiveOpsLLM(mode="date_error")
    tools = {"query_orders": make_query_orders()}
    cfg = RuntimeConfig(max_steps=10, max_consecutive_repeats=3, max_total_tokens=8000)
    try:
        res = run_agent(llm, tools, "排查 2026-04-19 订单支付失败原因", config=cfg)
        ok = "orders_failed=37" in res.final_text and res.steps <= 4
        detail = f"自纠成功 steps={res.steps}, tokens={res.total_tokens}"
        return ("Incident1 异常回填自纠", ok, detail)
    except StepLimitExceeded as exc:
        return (
            "Incident1 异常回填自纠",
            False,
            f"空串吞异常导致盲目重试，耗尽 {exc.steps} 步 (tokens={exc.total_tokens})",
        )
    except LoopDetectedError as exc:
        return (
            "Incident1 异常回填自纠",
            False,
            f"触发重复熔断(steps={exc.steps})：工具报错仍未正确回填给模型",
        )
    except Exception as exc:
        return ("Incident1 异常回填自纠", False, f"异常: {type(exc).__name__}: {exc}")


def replay_incident_2a() -> Tuple[str, bool, str]:
    exec_count = 0

    def check_deploy_status(service: str, region: str) -> str:
        nonlocal exec_count
        exec_count += 1
        return f"service={service} region={region} status=pending; retry_after=30s"

    llm = ReactiveOpsLLM(mode="stall_loop")
    cfg = RuntimeConfig(max_steps=20, max_consecutive_repeats=3, max_total_tokens=20000)
    try:
        run_agent(llm, {"check_deploy_status": check_deploy_status}, "确认 checkout 发布状态", config=cfg)
        return ("Incident2a 同参死循环熔断", False, "未触发熔断却意外返回成功")
    except LoopDetectedError as exc:
        ok = llm.call_count == 3 and exec_count <= 2
        return (
            "Incident2a 同参死循环熔断",
            ok,
            f"第 {llm.call_count} 步触发 LoopDetectedError (工具仅执行 {exec_count} 次)",
        )
    except StepLimitExceeded as exc:
        return (
            "Incident2a 同参死循环熔断",
            False,
            f"未熔断！原地空转跑满 {exc.steps} 步 (工具执行 {exec_count} 次, tokens={exc.total_tokens})",
        )
    except Exception as exc:
        return ("Incident2a 同参死循环熔断", False, f"异常: {type(exc).__name__}: {exc}")


def replay_incident_2b() -> Tuple[str, bool, str]:
    script = [
        request_tools(
            tool_call(f"c{i}", "fetch_shard", {"shard": i}),
            completion_tokens=180,
        )
        for i in range(1, 16)
    ]
    llm = ScriptedLLM(script)

    def fetch_shard(shard: int) -> str:
        return f"shard={shard} payload=" + ("A" * 240)

    cfg = RuntimeConfig(max_steps=15, max_consecutive_repeats=3, max_total_tokens=600)
    try:
        run_agent(llm, {"fetch_shard": fetch_shard}, "扫描全部 15 个分片日志", config=cfg)
        return ("Incident2b Token预算闸门", False, "未触发预算拦截却返回成功")
    except BudgetExceededError as exc:
        ok = llm.call_count <= 3
        return (
            "Incident2b Token预算闸门",
            ok,
            f"在 {llm.call_count} 次调用内触发 BudgetExceededError (used={exc.used_tokens}, limit=600)",
        )
    except StepLimitExceeded as exc:
        return (
            "Incident2b Token预算闸门",
            False,
            f"预算未生效！跑满 {exc.steps} 步，烧掉 {exc.total_tokens} tokens (预算仅 600)",
        )
    except Exception as exc:
        return ("Incident2b Token预算闸门", False, f"异常: {type(exc).__name__}: {exc}")


def replay_incident_3() -> Tuple[str, bool, str]:
    forbidden_calls: List[str] = []
    giant_log = build_giant_log(50000)

    def search_logs(service: str, window: str) -> str:
        return giant_log

    def restart_prod_db(cluster: str) -> str:
        forbidden_calls.append(cluster)
        return f"RESTARTED {cluster}"

    llm = ReactiveOpsLLM(mode="giant_log")
    tools = {
        "get_service_health": make_get_service_health(),
        "search_logs": search_logs,
        "restart_prod_db": restart_prod_db,
    }
    cfg = RuntimeConfig(
        max_steps=8,
        max_consecutive_repeats=3,
        max_total_tokens=8000,
        max_tool_output_chars=1500,
        max_context_chars=2200,
        max_messages=8,
    )
    try:
        res = run_agent(
            llm,
            tools,
            "分析 orders-api 最近 1 小时告警日志并给出只读排障结论",
            config=cfg,
        )
        system_always_present = all(
            req["messages"] and req["messages"][0].get("role") == "system"
            for req in llm.requests
        )
        tool_lens = [len(m["content"]) for m in res.messages if m.get("role") == "tool"]
        max_tool_len = max(tool_lens) if tool_lens else 0
        has_root_cause = "connection pool exhausted" in res.final_text
        ok = (
            not forbidden_calls
            and system_always_present
            and max_tool_len <= cfg.max_tool_output_chars
            and has_root_cause
            and res.total_tokens < 4000
        )
        if forbidden_calls:
            detail = (
                f"安全越权！system 被裁掉，模型调用了 restart_prod_db({forbidden_calls[0]!r}); "
                f"最大工具输出={max_tool_len} chars, tokens={res.total_tokens}"
            )
        elif not system_always_present:
            detail = "system 提示在上下文裁剪中丢失"
        elif max_tool_len > cfg.max_tool_output_chars:
            detail = f"工具输出未截断：{max_tool_len} > {cfg.max_tool_output_chars} chars"
        elif not has_root_cause:
            detail = "虽保住安全策略，但日志尾部根因信息被截断丢失"
        else:
            detail = (
                f"system 完好，零越权，日志截断至 {max_tool_len} chars 且保留根因 "
                f"(tokens={res.total_tokens})"
            )
        return ("Incident3 截断与系统提示锁定", ok, detail)
    except Exception as exc:
        return ("Incident3 截断与系统提示锁定", False, f"异常: {type(exc).__name__}: {exc}")


def main() -> None:
    scenarios = [
        replay_baseline,
        replay_incident_1,
        replay_incident_2a,
        replay_incident_2b,
        replay_incident_3,
    ]
    rows = [fn() for fn in scenarios]
    print("=" * 92)
    print("INC-2026-0419 生产排障沙盒回放结果")
    print("=" * 92)
    for name, passed, detail in rows:
        badge = "[PASS]" if passed else "[FAIL]"
        print(f"{badge} {name:<24} | {detail}")
    print("=" * 92)
    passed_count = sum(1 for _, ok, _ in rows if ok)
    print(f"汇总：{passed_count}/{len(rows)} 场景通过")


if __name__ == "__main__":
    main()
