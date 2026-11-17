"""演示：搭一个带两个工具的服务器，回放一段客户端会话，打印每条请求和响应。

运行（需要先完成 tool_server.py）：
    python3 demo.py            # 回放内置的会话
    python3 demo.py --stdio    # 真的从 stdin 逐行读取请求、向 stdout 写响应，可以手动粘贴 JSON 试试

和真实 MCP 的差别见 README“背景”一节：这里没有 initialize 握手，方法也只有 ping、tools/list、tools/call。
"""

import json
import sys

from tool_server import ToolServer, serve

NOTES = {
    "rag": "RAG = 检索 + 生成。先召回相关文档，再让模型基于文档回答。",
    "mcp": "MCP 统一了 host 与 tool server 之间的协议，模型侧仍是普通的函数调用。",
}

server = ToolServer("notes-server")


@server.register(
    "search_notes",
    "按关键词搜索笔记标题，返回匹配的标题列表。不知道确切标题时先用它。",
    {
        "type": "object",
        "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}},
        "required": ["query"],
        "additionalProperties": False,
    },
)
def search_notes(query, limit=5):
    return [k for k in NOTES if query.lower() in k][:limit]


@server.register(
    "read_note",
    "按标题读取一条笔记的全文。",
    {"type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"]},
)
def read_note(title):
    return NOTES[title]  # 标题不存在会抛 KeyError → 工具执行错误（isError）


SESSION = [
    {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "search_notes", "arguments": {"query": "m"}}},
    {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "read_note", "arguments": {"title": "mcp"}}},
    {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "read_note", "arguments": {"title": "agent"}}},
    {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "read_note", "arguments": {"name": "mcp"}}},
    {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "delete_note", "arguments": {}}},
    {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 3}},
    {"jsonrpc": "2.0", "id": 7, "method": "resources/list"},
]


def main() -> None:
    if "--stdio" in sys.argv:
        for line in sys.stdin:
            for out in serve(server, [line]):
                print(out, flush=True)
        return
    for request in SESSION:
        print(">>>", json.dumps(request, ensure_ascii=False))
        response = server.handle(request)
        print("<<<", "（通知，无响应）" if response is None else json.dumps(response, ensure_ascii=False))
        print()


if __name__ == "__main__":
    main()
