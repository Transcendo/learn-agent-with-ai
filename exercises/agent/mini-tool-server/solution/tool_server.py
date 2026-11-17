"""最小工具服务器（JSON-RPC 2.0，MCP 风格的教学子集）—— 参考实现。

需要实现 5 处 TODO：validate_arguments、ToolServer.list_tools、ToolServer.call_tool、
ToolServer.handle、serve。其余部分（错误码、ProtocolError、Tool、register、响应构造函数）已经写好。

这不是符合规范的 MCP 实现：没有 initialize / server/discover 握手、没有能力协商、
没有 resources 和 prompts、不支持批量请求，参数校验也只覆盖 JSON Schema 的一小部分。
它只保留了 MCP 工具调用中最值得动手体会的部分：发现（tools/list）、调用（tools/call）、
以及“协议错误”和“工具执行错误”这两类错误的区分。
"""

import json
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional

JSONRPC_VERSION = "2.0"

# JSON-RPC 2.0 规定的错误码（已提供）
PARSE_ERROR = -32700       # 收到的不是合法 JSON
INVALID_REQUEST = -32600   # 是 JSON，但不是合法的请求对象
METHOD_NOT_FOUND = -32601  # 方法不存在
INVALID_PARAMS = -32602    # params 不合法（本实验中：tools/call 缺少 name、工具不存在等）
INTERNAL_ERROR = -32603    # 服务器内部错误

# JSON Schema 类型名 → 检查函数。注意 bool 是 int 的子类：True 不应该被当成 integer。（已提供）
TYPE_CHECKS: Dict[str, Callable[[Any], bool]] = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
}


class ProtocolError(Exception):
    """协议层错误：handle 捕获后转换成 JSON-RPC 的 error 响应。（已提供）"""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class Tool:
    """一个已注册的工具。（已提供）"""

    name: str
    description: str
    input_schema: Dict[str, Any]   # JSON Schema 子集，见 validate_arguments
    fn: Callable[..., Any]         # 以关键字参数调用：fn(**arguments)


def make_result(request_id: Any, result: Any) -> Dict[str, Any]:
    """构造成功响应。（已提供）"""
    return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "result": result}


def make_error(request_id: Any, code: int, message: str) -> Dict[str, Any]:
    """构造错误响应。（已提供）"""
    return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "error": {"code": code, "message": message}}


def text_content(text: str, is_error: bool = False) -> Dict[str, Any]:
    """构造 tools/call 的 result：一个文本内容块 + isError 标记。（已提供）"""
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def validate_arguments(schema: Dict[str, Any], arguments: Dict[str, Any]) -> List[str]:
    """按 schema 校验参数，返回错误信息列表；列表为空表示校验通过。

    只需支持这个子集（schema 的顶层总是 {"type": "object", ...}）：
        "properties": {参数名: {"type": 类型名, "enum": [...]（可选）}}
        "required": [参数名, ...]
        "additionalProperties": False（可选；为 False 时不允许出现 properties 之外的参数）

    要求：
        - required 中的参数缺失：每个缺失参数一条错误，错误信息包含参数名
        - 参数类型不符（用 TYPE_CHECKS 判断）：错误信息包含参数名和期望的类型名
        - 有 enum 且值不在其中：错误信息包含参数名
        - additionalProperties 为 False 时出现未知参数：错误信息包含该参数名
        - 不在 properties 中、也没有禁止的额外参数：不检查
    错误顺序：先按 required 的顺序报缺失，再按 arguments 的键顺序报其余问题。
    """
    errors = []
    properties = schema.get("properties", {})
    for name in schema.get("required", []):
        if name not in arguments:
            errors.append(f"missing required argument '{name}'")
    for name, value in arguments.items():
        spec = properties.get(name)
        if spec is None:
            if schema.get("additionalProperties") is False:
                errors.append(f"unexpected argument '{name}'")
            continue
        expected = spec.get("type")
        if expected is not None and not TYPE_CHECKS[expected](value):
            errors.append(f"argument '{name}' should be {expected}, got {type(value).__name__}")
            continue
        if "enum" in spec and value not in spec["enum"]:
            errors.append(f"argument '{name}' must be one of {spec['enum']}")
    return errors


class ToolServer:
    """一个只提供 tools 的最小服务器。"""

    def __init__(self, name: str = "mini-tool-server"):
        self.name = name
        self._tools: Dict[str, Tool] = {}   # dict 保持插入顺序 = 注册顺序

    def register(self, name: str, description: str, input_schema: Dict[str, Any]):
        """装饰器：注册一个工具。（已提供）

            @server.register("add", "两数相加", {"type": "object", ...})
            def add(a, b): ...
        """
        def decorator(fn):
            if name in self._tools:
                raise ValueError(f"tool {name!r} already registered")
            self._tools[name] = Tool(name, description, input_schema, fn)
            return fn
        return decorator

    def list_tools(self) -> List[Dict[str, Any]]:
        """返回工具列表，顺序与注册顺序一致（确定的顺序便于客户端缓存）。

        每项：{"name": ..., "description": ..., "inputSchema": ...}
        注意键名是 inputSchema（驼峰），与 MCP 一致。不要把 fn 暴露出去。
        """
        return [{"name": t.name, "description": t.description, "inputSchema": t.input_schema}
                for t in self._tools.values()]

    def call_tool(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """执行一次工具调用，返回 tools/call 的 result。

        - 工具不存在：raise ProtocolError(INVALID_PARAMS, ...)，信息包含工具名（协议错误）
        - 参数校验失败：返回 text_content(所有错误用 "; " 连接, is_error=True)（工具执行错误）
        - 工具抛出异常：返回 text_content(..., is_error=True)，文本包含异常类型名和 str(e)，
          但不要包含 traceback
        - 成功：结果是 str 就原样返回；否则用 json.dumps(结果, ensure_ascii=False) 转成文本。
          返回 text_content(文本)
        """
        tool = self._tools.get(name)
        if tool is None:
            raise ProtocolError(INVALID_PARAMS, f"Unknown tool: {name}")
        errors = validate_arguments(tool.input_schema, arguments)
        if errors:
            return text_content("Invalid arguments: " + "; ".join(errors), is_error=True)
        try:
            output = tool.fn(**arguments)
        except Exception as e:
            return text_content(f"Tool '{name}' failed: {type(e).__name__}: {e}", is_error=True)
        text = output if isinstance(output, str) else json.dumps(output, ensure_ascii=False)
        return text_content(text)

    def handle(self, request: Any) -> Optional[Dict[str, Any]]:
        """处理一条已经解析好的 JSON-RPC 消息，返回响应 dict；通知（notification）返回 None。

        规则：
        1. request 不是 dict、jsonrpc 不是 "2.0"、或 method 不是字符串：
           返回 INVALID_REQUEST 错误。id 取 request 中的 id（取不到就用 None）。
           （JSON-RPC 允许批量请求，即 request 是 list；MCP 已不再支持，本实验也按非法请求处理。）
        2. 没有 "id" 键的是通知：照常处理，但不论成败都返回 None。
        3. 支持的方法：
           - "ping"：result 为 {}
           - "tools/list"：result 为 {"tools": self.list_tools()}
           - "tools/call"：params 必须是 dict，且 params["name"] 是字符串，否则 INVALID_PARAMS；
             params["arguments"] 可省略（视为 {}），给出时必须是 dict，否则 INVALID_PARAMS；
             result 为 self.call_tool(name, arguments)
           - 其他：METHOD_NOT_FOUND，信息包含方法名
        4. 处理过程中的 ProtocolError 转成对应的错误响应；其他意外异常转成 INTERNAL_ERROR。
        """
        if not isinstance(request, dict):
            return make_error(None, INVALID_REQUEST, "Invalid Request: expected a JSON object")
        request_id = request.get("id")
        if request.get("jsonrpc") != JSONRPC_VERSION or not isinstance(request.get("method"), str):
            return make_error(request_id, INVALID_REQUEST, "Invalid Request")
        is_notification = "id" not in request
        try:
            result = self._dispatch(request["method"], request.get("params"))
            response = make_result(request_id, result)
        except ProtocolError as e:
            response = make_error(request_id, e.code, e.message)
        except Exception as e:  # 兜底：不让一个坏请求拖垮整个服务器
            response = make_error(request_id, INTERNAL_ERROR, f"Internal error: {type(e).__name__}")
        return None if is_notification else response

    def _dispatch(self, method: str, params: Any) -> Any:
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": self.list_tools()}
        if method == "tools/call":
            if not isinstance(params, dict) or not isinstance(params.get("name"), str):
                raise ProtocolError(INVALID_PARAMS, "tools/call requires params.name (string)")
            arguments = params.get("arguments", {})
            if not isinstance(arguments, dict):
                raise ProtocolError(INVALID_PARAMS, "params.arguments must be an object")
            return self.call_tool(params["name"], arguments)
        raise ProtocolError(METHOD_NOT_FOUND, f"Method not found: {method}")


def serve(server: ToolServer, lines: Iterable[str]) -> List[str]:
    """模拟 stdio 传输：每行一条 JSON-RPC 消息，返回要写到 stdout 的各行响应。

    - 空行（strip 后为空）跳过
    - JSON 解析失败：输出 PARSE_ERROR 响应，id 为 None
    - 其余交给 server.handle；返回 None（通知）时不输出
    - 每条响应用 json.dumps(response, ensure_ascii=False) 序列化成一行
    真实的 stdio server 会在 `for line in sys.stdin` 中做同样的事，并在每行后 flush。
    """
    out = []
    for line in lines:
        if not line.strip():
            continue
        try:
            request = json.loads(line)
        except ValueError:
            response = make_error(None, PARSE_ERROR, "Parse error")
        else:
            response = server.handle(request)
        if response is not None:
            out.append(json.dumps(response, ensure_ascii=False))
    return out
