"""演示：结构化输出严格校验与定向错误回填修复循环的 4 个生产典型场景。

运行：python3 demo.py（需要先完成 schema_repair.py）

四个场景：
1. Markdown 代码块包裹导致严格模式语法失败 → 定向修复（并对比 allow_fence_extract=True）
2. 类型 / Python bool 陷阱 / 枚举 / 多余字段 + 业务规则双阶段定向修复
3. max_tokens 截断恢复：识别 TRUNCATED 并自动调高 max_tokens 预算，而非盲目原样重试
4. 模型安全拒答（refusal）：1 次调用后快速终止，不浪费重试次数
"""

from __future__ import annotations

import json
from typing import Any, Dict, List

from fake_llm import ScriptedLLM, json_reply, ok_reply, refusal_reply, truncated_reply
from schema_repair import RepairResult, run_schema_repair_loop

INVOICE_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "required": ["vendor", "currency", "start_date", "end_date", "items", "total_amount"],
    "additionalProperties": False,
    "properties": {
        "vendor": {"type": "string", "minLength": 1, "maxLength": 64},
        "currency": {"type": "string", "enum": ["CNY", "USD", "EUR"]},
        "start_date": {"type": "string", "minLength": 10, "maxLength": 10},
        "end_date": {"type": "string", "minLength": 10, "maxLength": 10},
        "notes": {"type": ["string", "null"], "maxLength": 200},
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["name", "qty", "unit_price"],
                "additionalProperties": False,
                "properties": {
                    "name": {"type": "string", "minLength": 1},
                    "qty": {"type": "integer", "minimum": 1},
                    "unit_price": {"type": "number", "minimum": 0},
                },
            },
        },
        "total_amount": {"type": "number", "minimum": 0},
    },
}

VALID_INVOICE: Dict[str, Any] = {
    "vendor": "星河云服务有限公司",
    "currency": "CNY",
    "start_date": "2026-01-01",
    "end_date": "2026-12-31",
    "notes": None,
    "items": [
        {"name": "GPU 算力节点", "qty": 2, "unit_price": 12000},
        {"name": "对象存储 10TB", "qty": 1, "unit_price": 1500},
    ],
    "total_amount": 25500,
}


def check_invoice_business_rules(data: Dict[str, Any]) -> List[str]:
    """跨字段业务规则：Schema 合法不等于业务正确。"""
    errors: List[str] = []
    if data["end_date"] < data["start_date"]:
        errors.append(
            f"end_date ({data['end_date']}) must be >= start_date ({data['start_date']})"
        )
    if not data["items"]:
        errors.append("items must contain at least 1 line item")
    expected_total = sum(item["qty"] * item["unit_price"] for item in data["items"])
    if abs(expected_total - data["total_amount"]) > 1e-6:
        errors.append(
            f"total_amount ({data['total_amount']}) must equal sum(qty * unit_price) ({expected_total})"
        )
    return errors


def _print_summary(title: str, result: RepairResult, llm: ScriptedLLM) -> None:
    budgets = [req["max_tokens"] for req in llm.requests]
    print(f"\n{'=' * 72}")
    print(title)
    print(f"{'=' * 72}")
    print(
        f"ok={result.ok} | status={result.status} | attempts={result.attempts} | "
        f"error_kind={result.error_kind.value if result.error_kind else None} | "
        f"max_tokens_per_call={budgets}"
    )
    for idx, msg in enumerate(result.messages):
        role = msg["role"].upper()
        content = msg["content"].replace("\n", "\n    ")
        print(f"  [{idx}] {role}:\n    {content}")
    if result.data is not None:
        print("  -> 最终结构化数据:", json.dumps(result.data, ensure_ascii=False))
    if result.errors:
        print("  -> 最终残留错误:", [e.format_line() for e in result.errors])


def scenario_1_markdown_fence_repair() -> None:
    fenced_text = (
        "好的，以下是从采购单中抽取的 JSON：\n"
        "```json\n"
        f"{json.dumps(VALID_INVOICE, ensure_ascii=False, indent=2)}\n"
        "```"
    )
    llm_strict = ScriptedLLM([
        ok_reply(fenced_text),
        json_reply(VALID_INVOICE),
    ])
    res_strict = run_schema_repair_loop(
        llm_strict,
        prompt="请从采购合同中抽取结构化发票 JSON。",
        schema=INVOICE_SCHEMA,
        business_validator=check_invoice_business_rules,
        allow_fence_extract=False,
    )
    _print_summary("场景 1a：Markdown 代码块 → 严格模式判 SYNTAX_ERROR 并定向修复", res_strict, llm_strict)

    llm_tolerant = ScriptedLLM([ok_reply(fenced_text)])
    res_tolerant = run_schema_repair_loop(
        llm_tolerant,
        prompt="请从采购合同中抽取结构化发票 JSON。",
        schema=INVOICE_SCHEMA,
        business_validator=check_invoice_business_rules,
        allow_fence_extract=True,
    )
    print(
        f"\n  [对比] 开启 allow_fence_extract=True 时直接提取成功："
        f"ok={res_tolerant.ok}, attempts={res_tolerant.attempts}"
    )


def scenario_2_schema_and_business_rule_repair() -> None:
    bad_schema_payload = {
        "vendor": "星河云服务有限公司",
        "currency": "RMB",  # 非法枚举，应为 CNY
        "start_date": "2026-12-31",
        "end_date": "2026-01-01",
        "notes": None,
        "extra_guess": "未定义的多余字段",  # 违反 additionalProperties: false
        "items": [
            {"name": "GPU 算力节点", "qty": 2, "unit_price": 12000},
            {"name": "对象存储 10TB", "qty": True, "unit_price": -100},  # bool 陷阱 + minimum 违反
        ],
        "total_amount": 99999,
    }
    bad_business_payload = {
        "vendor": "星河云服务有限公司",
        "currency": "CNY",
        "start_date": "2026-12-31",  # 日期倒挂：Schema 合法但违反业务规则
        "end_date": "2026-01-01",
        "notes": None,
        "items": [
            {"name": "GPU 算力节点", "qty": 2, "unit_price": 12000},
            {"name": "对象存储 10TB", "qty": 1, "unit_price": 1500},
        ],
        "total_amount": 20000,  # 金额合计不等于 25500
    }
    llm = ScriptedLLM([
        json_reply(bad_schema_payload),
        json_reply(bad_business_payload),
        json_reply(VALID_INVOICE),
    ])
    res = run_schema_repair_loop(
        llm,
        prompt="抽取年度算力采购单。",
        schema=INVOICE_SCHEMA,
        business_validator=check_invoice_business_rules,
        max_retries=3,
    )
    _print_summary("场景 2：类型 / bool 陷阱 / 枚举 + 跨字段业务规则双阶段修复", res, llm)


def scenario_3_truncation_recovery() -> None:
    partial_json = '{"vendor": "星河云服务有限公司", "currency": "CNY", "items": [{"name": "GPU'
    llm = ScriptedLLM([
        lambda _msgs, max_tok: (
            json_reply(VALID_INVOICE) if max_tok >= 256 else truncated_reply(partial_json)
        ),
        lambda _msgs, max_tok: (
            json_reply(VALID_INVOICE) if max_tok >= 256 else truncated_reply(partial_json)
        ),
    ])
    res = run_schema_repair_loop(
        llm,
        prompt="抽取完整采购单 JSON。",
        schema=INVOICE_SCHEMA,
        business_validator=check_invoice_business_rules,
        initial_max_tokens=128,
        max_tokens_cap=512,
        max_retries=2,
    )
    _print_summary("场景 3：max_tokens 截断恢复（自动扩大预算 128 -> 256）", res, llm)


def scenario_4_refusal_fast_fail() -> None:
    llm = ScriptedLLM([
        refusal_reply("根据安全策略，无法抽取包含个人敏感证件号的文档内容。"),
        json_reply(VALID_INVOICE),  # 绝不应该被调用到
    ])
    res = run_schema_repair_loop(
        llm,
        prompt="抽取这份含敏感身份信息的记录。",
        schema=INVOICE_SCHEMA,
        max_retries=3,
    )
    _print_summary("场景 4：模型安全拒答快速终止（1 次调用即退出，不浪费重试）", res, llm)


def main() -> None:
    scenario_1_markdown_fence_repair()
    scenario_2_schema_and_business_rule_repair()
    scenario_3_truncation_recovery()
    scenario_4_refusal_fast_fail()


if __name__ == "__main__":
    main()
