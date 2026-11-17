"""ex.agent.mini-loop 的验收测试。

在作答目录下运行：python3 -m unittest discover -s tests -t .
"""

import unittest

from agent_loop import AgentResult, StepLimitExceeded, execute_tool_call, run_agent
from fake_llm import ScriptedLLM, final_answer, request_tools, tool_call

TEMPERATURES = {"北京": 12, "上海": 18}


def add(a, b):
    return a + b


def get_weather(city):
    if city not in TEMPERATURES:
        raise ValueError(f"no weather data for {city}")
    return TEMPERATURES[city]


def divide(a, b):
    return a / b


TOOLS = {"add": add, "get_weather": get_weather}


class MessageAssertions(unittest.TestCase):
    def assertMessage(self, message, **expected):
        """检查 message 中的这些键等于期望值（允许 message 带有额外的键）。"""
        self.assertIsInstance(message, dict, f"消息应该是 dict，实际是 {type(message).__name__}")
        for key, value in expected.items():
            self.assertIn(key, message, f"消息缺少键 {key!r}：{message}")
            self.assertEqual(message[key], value, f"消息的 {key!r} 不符合预期：{message}")


class TestExecuteToolCall(MessageAssertions):
    def test_success_returns_string(self):
        out = execute_tool_call(TOOLS, tool_call("c1", "add", {"a": 2, "b": 3}))
        self.assertEqual(out, "5", "工具结果应转换为字符串 str(result)")

    def test_unknown_tool_returns_error_text(self):
        out = execute_tool_call(TOOLS, tool_call("c1", "search_web", {"q": "x"}))
        self.assertIsInstance(out, str)
        self.assertTrue(out.startswith("ERROR"), f"应以 ERROR 开头：{out!r}")
        self.assertIn("search_web", out, "错误信息里应包含模型请求的工具名，方便它纠正")

    def test_exception_returns_error_text(self):
        out = execute_tool_call({"divide": divide}, tool_call("c1", "divide", {"a": 1, "b": 0}))
        self.assertTrue(out.startswith("ERROR"), f"应以 ERROR 开头：{out!r}")
        self.assertIn("division by zero", out, "错误信息里应包含异常信息 str(e)")

    def test_bad_arguments_return_error_text(self):
        out = execute_tool_call(TOOLS, tool_call("c1", "add", {"a": 1, "c": 2}))
        self.assertTrue(out.startswith("ERROR"), f"参数不匹配（TypeError）也应回填错误：{out!r}")


class TestRunAgent(MessageAssertions):
    def test_plain_final_answer(self):
        llm = ScriptedLLM([final_answer("你好！")])
        result = run_agent(llm, TOOLS, "打个招呼")
        self.assertIsInstance(result, AgentResult)
        self.assertEqual(result.final_text, "你好！")
        self.assertEqual(result.steps, 1)
        self.assertEqual(llm.call_count, 1)
        self.assertEqual(len(result.messages), 2, f"应为 [user, assistant]：{result.messages}")
        self.assertMessage(result.messages[0], role="user", content="打个招呼")
        self.assertMessage(result.messages[1], role="assistant", content="你好！")
        self.assertEqual(llm.requests[0]["messages"], [{"role": "user", "content": "打个招呼"}],
                         "第一次调用模型时，上下文里应只有用户任务")

    def test_tool_names_are_given_to_llm(self):
        llm = ScriptedLLM([final_answer("ok")])
        run_agent(llm, TOOLS, "任务")
        names = llm.requests[0]["tool_names"]
        self.assertIsNotNone(names, "调用 llm 时要把可用工具名作为第二个参数传入：llm(messages, tool_names)")
        self.assertEqual(sorted(names), ["add", "get_weather"])

    def test_single_tool_call(self):
        llm = ScriptedLLM([
            request_tools(tool_call("call_1", "add", {"a": 2, "b": 3})),
            final_answer("2 + 3 = 5"),
        ])
        result = run_agent(llm, TOOLS, "2 加 3 等于几？")
        self.assertEqual(result.final_text, "2 + 3 = 5")
        self.assertEqual(result.steps, 2)
        msgs = result.messages
        self.assertEqual(len(msgs), 4, f"应为 [user, assistant(tool_calls), tool, assistant]：{msgs}")
        self.assertMessage(msgs[1], role="assistant",
                           tool_calls=[{"id": "call_1", "name": "add", "arguments": {"a": 2, "b": 3}}])
        self.assertMessage(msgs[2], role="tool", tool_call_id="call_1", content="5")
        self.assertMessage(msgs[3], role="assistant", content="2 + 3 = 5")
        # 第二次调用模型时，它必须能看到自己的工具调用和工具结果
        seen = llm.requests[1]["messages"]
        self.assertEqual(len(seen), 3)
        self.assertMessage(seen[1], role="assistant")
        self.assertMessage(seen[2], role="tool", tool_call_id="call_1", content="5")

    def test_multiple_tool_calls_in_one_response(self):
        order = []

        def logged_weather(city):
            order.append(city)
            return get_weather(city)

        llm = ScriptedLLM([
            request_tools(
                tool_call("call_1", "get_weather", {"city": "北京"}),
                tool_call("call_2", "get_weather", {"city": "上海"}),
            ),
            request_tools(tool_call("call_3", "add", {"a": 12, "b": 18})),
            final_answer("一共 30 度"),
        ])
        result = run_agent(llm, {"get_weather": logged_weather, "add": add}, "北京和上海的气温之和？")
        self.assertEqual(order, ["北京", "上海"], "同一回复中的多个工具调用都要执行，并且按顺序执行")
        self.assertEqual(result.steps, 3)
        tool_msgs = [m for m in result.messages if m.get("role") == "tool"]
        self.assertEqual([(m["tool_call_id"], m["content"]) for m in tool_msgs],
                         [("call_1", "12"), ("call_2", "18"), ("call_3", "30")])
        roles = [m["role"] for m in result.messages]
        self.assertEqual(roles, ["user", "assistant", "tool", "tool", "assistant", "tool", "assistant"])
        self.assertEqual(result.final_text, "一共 30 度")

    def test_content_with_tool_calls_is_not_final(self):
        llm = ScriptedLLM([
            request_tools(tool_call("call_1", "get_weather", {"city": "北京"}), content="我先查一下天气。"),
            final_answer("北京 12 度"),
        ])
        result = run_agent(llm, TOOLS, "北京多少度？")
        self.assertEqual(result.final_text, "北京 12 度",
                         "回复里有文字但同时有 tool_calls 时，不是最终回复，应继续执行工具")
        self.assertEqual(result.steps, 2)
        self.assertMessage(result.messages[1], role="assistant", content="我先查一下天气。")

    def test_tool_exception_is_fed_back(self):
        llm = ScriptedLLM([
            request_tools(tool_call("call_1", "divide", {"a": 1, "b": 0})),
            final_answer("不能除以 0"),
        ])
        result = run_agent(llm, {"divide": divide}, "1 除以 0 是多少？")
        self.assertEqual(result.final_text, "不能除以 0")
        fed_back = llm.requests[1]["messages"][-1]
        self.assertMessage(fed_back, role="tool", tool_call_id="call_1")
        self.assertTrue(fed_back["content"].startswith("ERROR"), fed_back)
        self.assertIn("division by zero", fed_back["content"])

    def test_unknown_tool_is_fed_back_and_model_can_recover(self):
        llm = ScriptedLLM([
            request_tools(tool_call("call_1", "weather", {"city": "北京"})),
            request_tools(tool_call("call_2", "get_weather", {"city": "北京"})),
            final_answer("北京 12 度"),
        ])
        result = run_agent(llm, TOOLS, "北京多少度？")
        self.assertEqual(result.final_text, "北京 12 度")
        first_result = llm.requests[1]["messages"][-1]
        self.assertMessage(first_result, role="tool", tool_call_id="call_1")
        self.assertTrue(first_result["content"].startswith("ERROR"), first_result)
        self.assertIn("weather", first_result["content"])
        self.assertMessage(result.messages[-2], role="tool", tool_call_id="call_2", content="12")

    def test_step_limit_exceeded(self):
        endless = [request_tools(tool_call(f"call_{i}", "add", {"a": i, "b": 1})) for i in range(10)]
        llm = ScriptedLLM(endless)
        with self.assertRaises(StepLimitExceeded) as ctx:
            run_agent(llm, TOOLS, "永远算不完", max_steps=3)
        self.assertEqual(llm.call_count, 3, "max_steps=3 时最多调用模型 3 次")
        self.assertEqual(ctx.exception.max_steps, 3)

    def test_finishing_exactly_at_step_limit_is_ok(self):
        llm = ScriptedLLM([
            request_tools(tool_call("call_1", "add", {"a": 1, "b": 1})),
            request_tools(tool_call("call_2", "add", {"a": 2, "b": 2})),
            final_answer("done"),
        ])
        result = run_agent(llm, TOOLS, "算两次", max_steps=3)
        self.assertEqual(result.final_text, "done", "第 max_steps 次调用给出最终回复时应正常返回（注意差一错误）")
        self.assertEqual(result.steps, 3)

    def test_stops_after_final_answer(self):
        llm = ScriptedLLM([final_answer("第一次"), final_answer("不应该被用到")])
        result = run_agent(llm, TOOLS, "任务")
        self.assertEqual(result.final_text, "第一次")
        self.assertEqual(llm.call_count, 1, "得到最终回复后不应再调用模型")


if __name__ == "__main__":
    unittest.main()
