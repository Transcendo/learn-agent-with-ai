"""ex.prompt.schema-repair-loop 的验收测试。

在作答目录下运行：python3 -m unittest discover -s tests -t .
"""

from __future__ import annotations

import json
import unittest
from typing import Any, Dict, List

from fake_llm import ScriptedLLM, json_reply, ok_reply, refusal_reply, truncated_reply
from schema_repair import (
    ErrorKind,
    ParseResult,
    RepairResult,
    ValidationError,
    build_repair_feedback,
    parse_and_classify,
    run_schema_repair_loop,
    validate_schema,
)

ORDER_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "required": ["order_id", "status", "start_date", "end_date", "items"],
    "additionalProperties": False,
    "properties": {
        "order_id": {"type": "string", "minLength": 3, "maxLength": 16},
        "status": {"type": "string", "enum": ["draft", "approved", "rejected"]},
        "start_date": {"type": "string", "minLength": 10, "maxLength": 10},
        "end_date": {"type": "string", "minLength": 10, "maxLength": 10},
        "urgent": {"type": "boolean"},
        "comment": {"type": ["string", "null"], "maxLength": 50},
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["sku", "qty", "amount"],
                "additionalProperties": False,
                "properties": {
                    "sku": {"type": "string", "minLength": 1},
                    "qty": {"type": "integer", "minimum": 1, "maximum": 100},
                    "amount": {"type": "number", "minimum": 0},
                },
            },
        },
    },
}

VALID_ORDER: Dict[str, Any] = {
    "order_id": "ORD-1001",
    "status": "approved",
    "start_date": "2026-03-01",
    "end_date": "2026-03-15",
    "urgent": False,
    "comment": None,
    "items": [
        {"sku": "A1", "qty": 2, "amount": 50.0},
        {"sku": "B2", "qty": 1, "amount": 25},
    ],
}


def check_date_order(data: Dict[str, Any]) -> List[str]:
    if data["end_date"] < data["start_date"]:
        return ["end_date must be >= start_date"]
    return []


class TestValidateSchema(unittest.TestCase):
    def test_valid_nested_object_all_types_and_nullable(self):
        errors = validate_schema(VALID_ORDER, ORDER_SCHEMA)
        self.assertEqual(errors, [], f"合法数据不应产生校验错误：{errors}")

        with_comment = dict(VALID_ORDER, comment="优先发货")
        self.assertEqual(validate_schema(with_comment, ORDER_SCHEMA), [])

    def test_bool_is_strictly_distinguished_from_int_and_number(self):
        # Python 中 isinstance(True, int) 为 True，必须显式拦截
        int_errs = validate_schema(True, {"type": "integer"})
        self.assertEqual(len(int_errs), 1)
        self.assertEqual((int_errs[0].path, int_errs[0].kind), ("$", "type"))

        num_errs = validate_schema(False, {"type": "number"})
        self.assertEqual(len(num_errs), 1)
        self.assertEqual((num_errs[0].path, num_errs[0].kind), ("$", "type"))

        float_as_int_errs = validate_schema(3.0, {"type": "integer"})
        self.assertEqual(len(float_as_int_errs), 1)
        self.assertEqual(float_as_int_errs[0].kind, "type")

        bool_errs = validate_schema(1, {"type": "boolean"})
        self.assertEqual(len(bool_errs), 1)
        self.assertEqual(bool_errs[0].kind, "type")

        # enum 也要避免 True == 1 / False == 0 的 Python 隐式相等陷阱
        enum_int_errs = validate_schema(True, {"enum": [0, 1]})
        self.assertEqual(len(enum_int_errs), 1)
        self.assertEqual(enum_int_errs[0].kind, "enum")

        enum_bool_errs = validate_schema(0, {"enum": [True, False]})
        self.assertEqual(len(enum_bool_errs), 1)
        self.assertEqual(enum_bool_errs[0].kind, "enum")

    def test_required_and_additional_properties_false(self):
        schema = {
            "type": "object",
            "required": ["name", "age"],
            "additionalProperties": False,
            "properties": {
                "name": {"type": "string"},
                "age": {"type": "integer"},
            },
        }
        errs = validate_schema({"name": "Alice", "extra_b": 1, "extra_a": 2}, schema)
        got = [(e.path, e.kind) for e in errs]
        self.assertEqual(
            got,
            [
                ("$.age", "required"),
                ("$.extra_a", "additionalProperties"),
                ("$.extra_b", "additionalProperties"),
            ],
        )

        # 未声明 additionalProperties: false 时默认允许额外字段
        permissive = {"type": "object", "properties": {"name": {"type": "string"}}}
        self.assertEqual(validate_schema({"name": "Alice", "extra": 123}, permissive), [])

    def test_numeric_and_string_bounds(self):
        schema = {
            "type": "object",
            "properties": {
                "score": {"type": "number", "minimum": 0, "maximum": 100},
                "code": {"type": "string", "minLength": 2, "maxLength": 4},
            },
        }
        # 精确边界值应通过
        self.assertEqual(validate_schema({"score": 0, "code": "AB"}, schema), [])
        self.assertEqual(validate_schema({"score": 100, "code": "ABCD"}, schema), [])

        low_errs = validate_schema({"score": -0.5, "code": "A"}, schema)
        self.assertEqual([(e.path, e.kind) for e in low_errs], [("$.code", "minLength"), ("$.score", "minimum")])

        high_errs = validate_schema({"score": 101, "code": "ABCDE"}, schema)
        self.assertEqual([(e.path, e.kind) for e in high_errs], [("$.code", "maxLength"), ("$.score", "maximum")])

    def test_enum_and_nested_array_item_paths_and_deterministic_sort(self):
        payload = {
            "order_id": "ORD-1001",
            "status": "pending",  # enum 违例
            "start_date": "2026-03-01",
            "end_date": "2026-03-15",
            "items": [
                {"sku": "A1", "qty": 1, "amount": 10},
                {"sku": "", "qty": True, "amount": -5},  # 嵌套数组下标 [1] 下的多条错误
            ],
        }
        errs = validate_schema(payload, ORDER_SCHEMA)
        got = [(e.path, e.kind) for e in errs]
        self.assertEqual(
            got,
            [
                ("$.items[1].amount", "minimum"),
                ("$.items[1].qty", "type"),
                ("$.items[1].sku", "minLength"),
                ("$.status", "enum"),
            ],
            f"嵌套数组路径和确定性排序不符合预期：{errs}",
        )
        # 检查排序本身确实按 (path, kind, message) 严格单调
        keys = [(e.path, e.kind, e.message) for e in errs]
        self.assertEqual(keys, sorted(keys))

    def test_business_validator_runs_after_valid_schema(self):
        rubric_schema = {
            "type": "object",
            "required": ["weights"],
            "properties": {
                "weights": {
                    "type": "array",
                    "items": {"type": "integer", "minimum": 1},
                }
            },
        }

        def check_weight_sum(data: Dict[str, Any]) -> List[str]:
            total = sum(data["weights"])
            return [] if total == 10 else [f"sum(weights) must equal 10, got {total}"]

        errs = validate_schema({"weights": [3, 4]}, rubric_schema, business_validator=check_weight_sum)
        self.assertEqual(len(errs), 1)
        self.assertEqual(errs[0].path, "$")
        self.assertEqual(errs[0].kind, "business_rule")
        self.assertIn("sum(weights)", errs[0].message)

        self.assertEqual(validate_schema({"weights": [3, 7]}, rubric_schema, business_validator=check_weight_sum), [])

    def test_business_validator_not_called_when_schema_fails(self):
        called = False

        def should_not_run(_data: Any) -> List[str]:
            nonlocal called
            called = True
            return ["should never run on invalid schema"]

        broken = {"order_id": "X"}  # 缺必填字段且 minLength 不满足
        errs = validate_schema(broken, ORDER_SCHEMA, business_validator=should_not_run)
        self.assertTrue(len(errs) > 0)
        self.assertFalse(called, "Schema 校验未通过时不应调用 business_validator，防止 KeyError/TypeError")


class TestParseAndClassify(unittest.TestCase):
    def test_refusal_classified_with_highest_priority(self):
        res1 = parse_and_classify("Sorry, I cannot assist with that.", "refusal", ORDER_SCHEMA)
        self.assertFalse(res1.ok)
        self.assertEqual(res1.error_kind, ErrorKind.REFUSAL)
        self.assertEqual(len(res1.errors), 1)
        self.assertEqual(res1.errors[0].kind, "refusal")

        # 即使文本碰巧是合法 JSON，只要 stop_reason=="refusal" 也必须判为 REFUSAL
        res2 = parse_and_classify(json.dumps(VALID_ORDER), "refusal", ORDER_SCHEMA)
        self.assertFalse(res2.ok)
        self.assertEqual(res2.error_kind, ErrorKind.REFUSAL)

    def test_truncation_detected_before_json_parse(self):
        # 截断的半截 JSON 必须判为 TRUNCATED，绝不能误判为 SYNTAX_ERROR
        partial = '{"order_id": "ORD-1001", "items": [{"sku": "A1"'
        res1 = parse_and_classify(partial, "max_tokens", ORDER_SCHEMA)
        self.assertFalse(res1.ok)
        self.assertEqual(res1.error_kind, ErrorKind.TRUNCATED)
        self.assertEqual(res1.errors[0].kind, "truncated")

        # 即使碰巧截断在合法 JSON 边界，stop_reason=="max_tokens" 仍不可信
        res2 = parse_and_classify("123", "max_tokens", {"type": "integer"})
        self.assertFalse(res2.ok)
        self.assertEqual(res2.error_kind, ErrorKind.TRUNCATED)

    def test_syntax_error_and_fence_extraction_toggle(self):
        fenced = f"结果如下：\n```json\n{json.dumps(VALID_ORDER, ensure_ascii=False)}\n```"

        strict_res = parse_and_classify(fenced, "stop", ORDER_SCHEMA, allow_fence_extract=False)
        self.assertFalse(strict_res.ok)
        self.assertEqual(strict_res.error_kind, ErrorKind.SYNTAX_ERROR)
        self.assertIsNone(strict_res.data)

        extracted_res = parse_and_classify(fenced, "stop", ORDER_SCHEMA, allow_fence_extract=True)
        self.assertTrue(extracted_res.ok, f"开启 allow_fence_extract 后应能提取代码块内 JSON：{extracted_res}")
        self.assertEqual(extracted_res.data, VALID_ORDER)
        self.assertIsNone(extracted_res.error_kind)

        # 代码块内本身 JSON 损坏时仍应判 SYNTAX_ERROR
        broken_fence = "```json\n{\"order_id\": \"ORD-1001\",}\n```"
        broken_res = parse_and_classify(broken_fence, "stop", ORDER_SCHEMA, allow_fence_extract=True)
        self.assertFalse(broken_res.ok)
        self.assertEqual(broken_res.error_kind, ErrorKind.SYNTAX_ERROR)

    def test_schema_and_business_errors_classified_as_schema_or_semantic(self):
        # Schema 合法但 end_date < start_date
        bad_dates = dict(VALID_ORDER, start_date="2026-05-10", end_date="2026-05-01")
        res = parse_and_classify(
            json.dumps(bad_dates),
            "stop",
            ORDER_SCHEMA,
            business_validator=check_date_order,
        )
        self.assertFalse(res.ok)
        self.assertIsNone(res.data)
        self.assertEqual(res.error_kind, ErrorKind.SCHEMA_OR_SEMANTIC_ERROR)
        self.assertEqual(len(res.errors), 1)
        self.assertEqual(res.errors[0].kind, "business_rule")


class TestBuildRepairFeedback(unittest.TestCase):
    def test_feedback_includes_field_paths_and_business_messages(self):
        outcome = ParseResult(
            ok=False,
            error_kind=ErrorKind.SCHEMA_OR_SEMANTIC_ERROR,
            errors=[
                ValidationError("$.items[1].amount", "minimum", "must be >= 0, got -5"),
                ValidationError("$", "business_rule", "end_date must be >= start_date"),
            ],
        )
        feedback = build_repair_feedback(outcome)
        self.assertIn("$.items[1].amount", feedback)
        self.assertIn("must be >= 0", feedback)
        self.assertIn("end_date must be >= start_date", feedback)

    def test_feedback_for_truncation_mentions_truncation_and_budget(self):
        outcome = ParseResult(
            ok=False,
            error_kind=ErrorKind.TRUNCATED,
            errors=[ValidationError("$", "truncated", "output truncated")],
        )
        feedback = build_repair_feedback(outcome, next_max_tokens=512)
        lowered = feedback.lower()
        self.assertTrue("truncat" in lowered or "max_tokens" in lowered, feedback)
        self.assertIn("512", feedback)


class TestRunSchemaRepairLoop(unittest.TestCase):
    def test_first_attempt_success_with_system_prompt(self):
        llm = ScriptedLLM([json_reply(VALID_ORDER)])
        result = run_schema_repair_loop(
            llm,
            prompt="抽取订单",
            schema=ORDER_SCHEMA,
            system_prompt="你是一个只输出合法 JSON 的抽取器。",
            business_validator=check_date_order,
        )
        self.assertIsInstance(result, RepairResult)
        self.assertTrue(result.ok)
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.data, VALID_ORDER)
        self.assertIsNone(result.error_kind)
        self.assertEqual(result.attempts, 1)
        self.assertEqual(result.errors, [])
        self.assertEqual(llm.call_count, 1)
        self.assertEqual([m["role"] for m in result.messages], ["system", "user", "assistant"])

    def test_syntax_error_repaired_on_second_attempt(self):
        llm = ScriptedLLM([
            ok_reply("```json\n" + json.dumps(VALID_ORDER) + "\n```"),
            json_reply(VALID_ORDER),
        ])
        result = run_schema_repair_loop(
            llm,
            prompt="抽取订单",
            schema=ORDER_SCHEMA,
            allow_fence_extract=False,
            max_retries=2,
        )
        self.assertTrue(result.ok)
        self.assertEqual(result.attempts, 2)
        self.assertEqual([m["role"] for m in result.messages], ["user", "assistant", "user", "assistant"])
        repair_prompt = llm.requests[1]["messages"][-1]["content"]
        self.assertIn("JSON", repair_prompt.upper())

    def test_schema_then_business_rule_multi_round_repair(self):
        round1_bad_schema = {
            "order_id": "ORD-1001",
            "status": "approved",
            "start_date": "2026-06-20",
            "end_date": "2026-06-10",
            "items": [
                {"sku": "A1", "qty": 2, "amount": 50},
                {"sku": "B2", "qty": True, "amount": -10},
            ],
        }
        round2_bad_business = {
            "order_id": "ORD-1001",
            "status": "approved",
            "start_date": "2026-06-20",
            "end_date": "2026-06-10",  # Schema 通过，但违反业务规则
            "items": [
                {"sku": "A1", "qty": 2, "amount": 50},
                {"sku": "B2", "qty": 1, "amount": 10},
            ],
        }
        round3_fixed = dict(round2_bad_business, end_date="2026-06-25")

        llm = ScriptedLLM([
            json_reply(round1_bad_schema),
            json_reply(round2_bad_business),
            json_reply(round3_fixed),
        ])
        result = run_schema_repair_loop(
            llm,
            prompt="抽取订单并校验日期",
            schema=ORDER_SCHEMA,
            business_validator=check_date_order,
            max_retries=3,
        )
        self.assertTrue(result.ok)
        self.assertEqual(result.attempts, 3)
        self.assertEqual(result.data, round3_fixed)

        # 第 2 次调用的修复消息必须点名具体的字段路径
        feedback_1 = llm.requests[1]["messages"][-1]["content"]
        self.assertIn("$.items[1].amount", feedback_1)
        self.assertIn("$.items[1].qty", feedback_1)

        # 第 3 次调用的修复消息必须包含业务规则报错
        feedback_2 = llm.requests[2]["messages"][-1]["content"]
        self.assertIn("end_date must be >= start_date", feedback_2)

    def test_refusal_fast_exit_single_llm_call_no_fallback(self):
        fallback_called = False

        def fallback(_outcome: ParseResult) -> Any:
            nonlocal fallback_called
            fallback_called = True
            return {"fallback": True}

        llm = ScriptedLLM([
            refusal_reply("Refused: sensitive PII detected."),
            json_reply(VALID_ORDER),
        ])
        result = run_schema_repair_loop(
            llm,
            prompt="抽取含隐私的订单",
            schema=ORDER_SCHEMA,
            max_retries=3,
            fallback=fallback,
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.status, "refusal")
        self.assertEqual(result.error_kind, ErrorKind.REFUSAL)
        self.assertEqual(result.attempts, 1)
        self.assertEqual(llm.call_count, 1, "模型拒答时必须立即停止，不能浪费重试次数")
        self.assertFalse(fallback_called, "拒答属于策略终止，不应静默走重试耗尽 fallback")
        self.assertIsNone(result.data)

    def test_truncation_bumps_max_tokens_and_respects_cap(self):
        partial = '{"order_id": "ORD-1001", "status": "approved"'
        # 第 1、2、3 次均模拟截断，第 4 次只有当 max_tokens == 300 时才返回完整结果
        llm = ScriptedLLM([
            truncated_reply(partial),
            truncated_reply(partial),
            truncated_reply(partial),
            lambda _msgs, max_tok: (
                json_reply(VALID_ORDER) if max_tok == 300 else truncated_reply(partial)
            ),
        ])
        result = run_schema_repair_loop(
            llm,
            prompt="抽取订单",
            schema=ORDER_SCHEMA,
            max_retries=3,
            initial_max_tokens=100,
            max_tokens_cap=300,
        )
        self.assertTrue(result.ok)
        self.assertEqual(result.attempts, 4)
        budgets = [req["max_tokens"] for req in llm.requests]
        self.assertEqual(budgets, [100, 200, 300, 300], "每次截断应翻倍 max_tokens 且不得超过 max_tokens_cap")

        # 确认回填提示里明确告知了截断
        feedback = llm.requests[1]["messages"][-1]["content"].lower()
        self.assertTrue("truncat" in feedback or "max_tokens" in feedback, feedback)

    def test_non_truncation_errors_keep_max_tokens_unchanged(self):
        llm = ScriptedLLM([
            ok_reply("not json"),
            json_reply({"order_id": "X"}),
            json_reply(VALID_ORDER),
        ])
        result = run_schema_repair_loop(
            llm,
            prompt="抽取订单",
            schema=ORDER_SCHEMA,
            max_retries=2,
            initial_max_tokens=180,
            max_tokens_cap=1024,
        )
        self.assertTrue(result.ok)
        self.assertEqual([req["max_tokens"] for req in llm.requests], [180, 180, 180])

    def test_retry_exhaustion_without_and_with_fallback(self):
        bad_payload = dict(VALID_ORDER, status="unknown_status")

        # 无 fallback：返回 status="exhausted"，且消息历史末尾不应多出未使用的 user 修复消息
        llm_no_fb = ScriptedLLM([json_reply(bad_payload) for _ in range(5)])
        res_no_fb = run_schema_repair_loop(llm_no_fb, prompt="抽取", schema=ORDER_SCHEMA, max_retries=2)
        self.assertFalse(res_no_fb.ok)
        self.assertEqual(res_no_fb.status, "exhausted")
        self.assertIsNone(res_no_fb.data)
        self.assertEqual(res_no_fb.error_kind, ErrorKind.SCHEMA_OR_SEMANTIC_ERROR)
        self.assertEqual(res_no_fb.attempts, 3)
        self.assertEqual(llm_no_fb.call_count, 3)
        self.assertEqual(res_no_fb.messages[-1]["role"], "assistant")
        self.assertEqual(len(res_no_fb.errors), 1)
        self.assertEqual(res_no_fb.errors[0].path, "$.status")

        # 有 fallback：耗尽重试后调用 fallback(last_outcome)
        seen_outcomes: List[ParseResult] = []

        def make_fallback(outcome: ParseResult) -> Dict[str, Any]:
            seen_outcomes.append(outcome)
            return {"manual_review": True, "error_kind": outcome.error_kind.value if outcome.error_kind else None}

        llm_fb = ScriptedLLM([json_reply(bad_payload) for _ in range(5)])
        res_fb = run_schema_repair_loop(
            llm_fb,
            prompt="抽取",
            schema=ORDER_SCHEMA,
            max_retries=1,
            fallback=make_fallback,
        )
        self.assertFalse(res_fb.ok)
        self.assertEqual(res_fb.status, "fallback")
        self.assertEqual(res_fb.attempts, 2)
        self.assertEqual(res_fb.data, {"manual_review": True, "error_kind": "SCHEMA_OR_SEMANTIC_ERROR"})
        self.assertEqual(res_fb.error_kind, ErrorKind.SCHEMA_OR_SEMANTIC_ERROR)
        self.assertEqual(len(seen_outcomes), 1)
        self.assertEqual(seen_outcomes[0].errors[0].path, "$.status")

    def test_boundary_zero_retries_and_finishing_on_exact_last_retry(self):
        # max_retries=0：仅初次调用 1 次，失败即耗尽，不重试
        llm_zero = ScriptedLLM([ok_reply("{broken"), json_reply(VALID_ORDER)])
        res_zero = run_schema_repair_loop(llm_zero, prompt="抽取", schema=ORDER_SCHEMA, max_retries=0)
        self.assertFalse(res_zero.ok)
        self.assertEqual(res_zero.status, "exhausted")
        self.assertEqual(res_zero.attempts, 1)
        self.assertEqual(llm_zero.call_count, 1)

        # 恰好在第 1 + max_retries 次成功时应正常返回 ok=True（防差一错误）
        llm_edge = ScriptedLLM([ok_reply("{bad"), ok_reply("{still bad"), json_reply(VALID_ORDER)])
        res_edge = run_schema_repair_loop(llm_edge, prompt="抽取", schema=ORDER_SCHEMA, max_retries=2)
        self.assertTrue(res_edge.ok)
        self.assertEqual(res_edge.status, "ok")
        self.assertEqual(res_edge.attempts, 3)

        # 负数 max_retries 应抛 ValueError
        with self.assertRaises(ValueError):
            run_schema_repair_loop(ScriptedLLM([]), prompt="抽取", schema=ORDER_SCHEMA, max_retries=-1)


if __name__ == "__main__":
    unittest.main()
