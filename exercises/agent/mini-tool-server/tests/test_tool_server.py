"""ex.agent.mini-tool-server 的验收测试。

在作答目录下运行：python3 -m unittest discover -s tests -t .
"""

import json
import unittest

from tool_server import (
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    ToolServer,
    serve,
    validate_arguments,
)

ADD_SCHEMA = {
    "type": "object",
    "properties": {"a": {"type": "number"}, "b": {"type": "number"}},
    "required": ["a", "b"],
}

WEATHER_SCHEMA = {
    "type": "object",
    "properties": {
        "city": {"type": "string"},
        "unit": {"type": "string", "enum": ["c", "f"]},
    },
    "required": ["city"],
    "additionalProperties": False,
}

TEMPERATURES = {"北京": 12, "上海": 18}


def build_server():
    server = ToolServer()
    calls = []

    @server.register("add", "两数相加。需要算术结果时使用。", ADD_SCHEMA)
    def add(a, b):
        calls.append(("add", a, b))
        return a + b

    @server.register("get_weather", "查询城市当前气温。", WEATHER_SCHEMA)
    def get_weather(city, unit="c"):
        calls.append(("get_weather", city, unit))
        if city not in TEMPERATURES:
            raise KeyError(f"no data for {city}")
        t = TEMPERATURES[city]
        return {"city": city, "temp": t if unit == "c" else t * 9 / 5 + 32, "unit": unit}

    @server.register("echo", "原样返回文本。", {"type": "object",
                                               "properties": {"text": {"type": "string"}},
                                               "required": ["text"]})
    def echo(text):
        return text

    return server, calls


def req(method, params=None, request_id=1):
    message = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        message["params"] = params
    if request_id is not None:
        message["id"] = request_id
    return message


class TestValidateArguments(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(validate_arguments(ADD_SCHEMA, {"a": 1, "b": 2.5}), [])
        self.assertEqual(validate_arguments(WEATHER_SCHEMA, {"city": "北京", "unit": "f"}), [])

    def test_missing_required_one_error_each(self):
        errors = validate_arguments(ADD_SCHEMA, {})
        self.assertEqual(len(errors), 2, f"缺两个必填参数应报两条错误：{errors}")
        self.assertIn("a", errors[0])
        self.assertIn("b", errors[1])

    def test_wrong_type_mentions_name_and_type(self):
        errors = validate_arguments(ADD_SCHEMA, {"a": "1", "b": 2})
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("a", errors[0])
        self.assertIn("number", errors[0])

    def test_bool_is_not_a_number(self):
        errors = validate_arguments(ADD_SCHEMA, {"a": True, "b": 2})
        self.assertEqual(len(errors), 1, "Python 中 True 是 int 的子类，但在 JSON Schema 里 boolean 不是 number")

    def test_integer_rejects_float(self):
        schema = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}
        self.assertEqual(validate_arguments(schema, {"n": 3}), [])
        self.assertEqual(len(validate_arguments(schema, {"n": 3.5})), 1)

    def test_enum(self):
        errors = validate_arguments(WEATHER_SCHEMA, {"city": "北京", "unit": "k"})
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("unit", errors[0])

    def test_additional_properties_false(self):
        errors = validate_arguments(WEATHER_SCHEMA, {"city": "北京", "lang": "zh"})
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("lang", errors[0])

    def test_extra_args_allowed_when_not_forbidden(self):
        self.assertEqual(validate_arguments(ADD_SCHEMA, {"a": 1, "b": 2, "note": "x"}), [])


class TestToolsList(unittest.TestCase):
    def test_list_in_registration_order(self):
        server, _ = build_server()
        resp = server.handle(req("tools/list"))
        self.assertEqual(resp["jsonrpc"], "2.0")
        self.assertEqual(resp["id"], 1)
        self.assertNotIn("error", resp)
        tools = resp["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], ["add", "get_weather", "echo"])
        self.assertEqual(tools[1]["description"], "查询城市当前气温。")
        self.assertEqual(tools[1]["inputSchema"], WEATHER_SCHEMA, "键名是 inputSchema（驼峰）")
        self.assertEqual(set(tools[0]), {"name", "description", "inputSchema"}, "不要把 Python 函数等内部字段暴露出去")

    def test_list_is_json_serializable(self):
        server, _ = build_server()
        json.dumps(server.handle(req("tools/list")))

    def test_ping(self):
        server, _ = build_server()
        self.assertEqual(server.handle(req("ping", request_id="p1")), {"jsonrpc": "2.0", "id": "p1", "result": {}})


class TestToolsCall(unittest.TestCase):
    def setUp(self):
        self.server, self.calls = build_server()

    def call(self, name, arguments=None, request_id=7):
        params = {"name": name}
        if arguments is not None:
            params["arguments"] = arguments
        return self.server.handle(req("tools/call", params, request_id))

    def test_valid_call_returns_text_content(self):
        resp = self.call("add", {"a": 2, "b": 3})
        self.assertEqual(resp, {"jsonrpc": "2.0", "id": 7,
                                "result": {"content": [{"type": "text", "text": "5"}], "isError": False}})

    def test_string_result_is_not_json_encoded(self):
        resp = self.call("echo", {"text": "你好"})
        self.assertEqual(resp["result"]["content"][0]["text"], "你好", "字符串结果原样返回，不要再套一层引号")

    def test_dict_result_is_json_text(self):
        resp = self.call("get_weather", {"city": "北京"})
        text = resp["result"]["content"][0]["text"]
        self.assertEqual(json.loads(text), {"city": "北京", "temp": 12, "unit": "c"})
        self.assertIn("北京", text, "用 ensure_ascii=False，中文不要被转义成 \\uXXXX")

    def test_missing_argument_is_tool_error_and_tool_not_run(self):
        resp = self.call("add", {"a": 1})
        self.assertNotIn("error", resp, "参数校验失败是工具执行错误（isError），不是 JSON-RPC 协议错误")
        self.assertTrue(resp["result"]["isError"])
        self.assertIn("b", resp["result"]["content"][0]["text"])
        self.assertEqual(self.calls, [], "参数不合法时不应执行工具")

    def test_wrong_type_is_tool_error(self):
        resp = self.call("get_weather", {"city": 42})
        self.assertTrue(resp["result"]["isError"])
        self.assertIn("city", resp["result"]["content"][0]["text"])
        self.assertEqual(self.calls, [])

    def test_all_validation_errors_reported(self):
        resp = self.call("get_weather", {"unit": "k", "lang": "zh"})
        text = resp["result"]["content"][0]["text"]
        for name in ("city", "unit", "lang"):
            self.assertIn(name, text, f"一次报告全部问题，模型才能一次改对：{text}")

    def test_arguments_may_be_omitted(self):
        resp = self.call("add")  # 不带 arguments：视为 {}，然后校验出缺参
        self.assertNotIn("error", resp)
        self.assertTrue(resp["result"]["isError"])

    def test_tool_exception_is_tool_error(self):
        resp = self.call("get_weather", {"city": "火星"})
        self.assertNotIn("error", resp, "工具内部异常要放进 result 并标记 isError，让模型能看到并纠正")
        result = resp["result"]
        self.assertTrue(result["isError"])
        text = result["content"][0]["text"]
        self.assertIn("KeyError", text)
        self.assertIn("火星", text)
        self.assertNotIn("Traceback", text, "不要把 traceback 泄露给客户端")

    def test_unknown_tool_is_protocol_error(self):
        resp = self.call("search_web", {"q": "x"})
        self.assertNotIn("result", resp)
        self.assertEqual(resp["id"], 7)
        self.assertEqual(resp["error"]["code"], INVALID_PARAMS)
        self.assertIn("search_web", resp["error"]["message"])

    def test_missing_name_is_invalid_params(self):
        resp = self.server.handle(req("tools/call", {"arguments": {}}))
        self.assertEqual(resp["error"]["code"], INVALID_PARAMS)

    def test_params_not_object_is_invalid_params(self):
        resp = self.server.handle(req("tools/call", ["add", 1, 2]))
        self.assertEqual(resp["error"]["code"], INVALID_PARAMS)

    def test_arguments_not_object_is_invalid_params(self):
        resp = self.server.handle(req("tools/call", {"name": "add", "arguments": [1, 2]}))
        self.assertEqual(resp["error"]["code"], INVALID_PARAMS)

    def test_unexpected_server_failure_is_internal_error(self):
        server = ToolServer()

        @server.register("boom", "x", {"type": "object", "properties": {}})
        def boom():
            return "ok"

        server.call_tool = lambda name, arguments: 1 / 0  # 模拟服务器自身的 bug
        resp = server.handle(req("tools/call", {"name": "boom"}))
        self.assertEqual(resp["error"]["code"], INTERNAL_ERROR)
        self.assertEqual(resp["id"], 1)


class TestProtocol(unittest.TestCase):
    def setUp(self):
        self.server, self.calls = build_server()

    def test_unknown_method(self):
        resp = self.server.handle(req("resources/list", request_id="abc"))
        self.assertEqual(resp["id"], "abc", "响应的 id 必须和请求的 id 一致（类型也不变）")
        self.assertEqual(resp["error"]["code"], METHOD_NOT_FOUND)
        self.assertIn("resources/list", resp["error"]["message"])
        self.assertNotIn("result", resp, "result 和 error 只能出现一个")

    def test_wrong_jsonrpc_version(self):
        resp = self.server.handle({"jsonrpc": "1.0", "id": 3, "method": "ping"})
        self.assertEqual(resp["error"]["code"], INVALID_REQUEST)
        self.assertEqual(resp["id"], 3)

    def test_method_not_string(self):
        resp = self.server.handle({"jsonrpc": "2.0", "id": 4, "method": 42})
        self.assertEqual(resp["error"]["code"], INVALID_REQUEST)

    def test_non_object_request(self):
        for bad in (["not", "an", "object"], "ping", 5, None):
            resp = self.server.handle(bad)
            self.assertEqual(resp["error"]["code"], INVALID_REQUEST, f"输入 {bad!r}")
            self.assertIsNone(resp["id"])

    def test_notification_gets_no_response_but_runs(self):
        resp = self.server.handle(req("tools/call", {"name": "add", "arguments": {"a": 1, "b": 2}}, request_id=None))
        self.assertIsNone(resp, "没有 id 的消息是通知，服务器不能回复")
        self.assertEqual(self.calls, [("add", 1, 2)], "通知照常处理")

    def test_notification_with_error_still_silent(self):
        self.assertIsNone(self.server.handle(req("no/such/method", request_id=None)))
        self.assertIsNone(self.server.handle(req("tools/call", {"name": "nope"}, request_id=None)))

    def test_id_null_is_not_a_notification(self):
        resp = self.server.handle({"jsonrpc": "2.0", "id": None, "method": "ping"})
        self.assertIsNotNone(resp, "判断通知看的是有没有 id 这个键，而不是 id 是否为假值")

    def test_id_zero_is_not_a_notification(self):
        resp = self.server.handle(req("ping", request_id=0))
        self.assertEqual(resp, {"jsonrpc": "2.0", "id": 0, "result": {}})


class TestServe(unittest.TestCase):
    def test_line_session(self):
        server, calls = build_server()
        lines = [
            json.dumps(req("tools/list", request_id=1)),
            "",
            json.dumps(req("tools/call", {"name": "add", "arguments": {"a": 1, "b": 2}}, request_id=2)),
            '{"jsonrpc": "2.0", "method": "notifications/cancelled"}',
            "{not json",
            json.dumps(req("tools/call", {"name": "echo", "arguments": {"text": "完成"}}, request_id=3)),
        ]
        out = serve(server, lines)
        self.assertEqual(len(out), 4, f"空行跳过、通知不回复：{out}")
        for line in out:
            self.assertNotIn("\n", line, "每条响应必须是一行")
        responses = [json.loads(line) for line in out]
        self.assertEqual([r["id"] for r in responses], [1, 2, None, 3])
        self.assertEqual(responses[1]["result"]["content"][0]["text"], "3")
        self.assertEqual(responses[2]["error"]["code"], PARSE_ERROR)
        self.assertIn("完成", out[3], "序列化时用 ensure_ascii=False")


if __name__ == "__main__":
    unittest.main()
