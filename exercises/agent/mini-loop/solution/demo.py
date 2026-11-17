"""演示：用两个工具（get_weather、add）跑一遍 Agent 循环，并打印完整的消息历史。

运行：python3 demo.py（需要先完成 agent_loop.py）

剧本：模型先并行查询两个城市的气温，再调用 add 求和，最后给出回答。
"""

from agent_loop import run_agent
from fake_llm import ScriptedLLM, final_answer, request_tools, tool_call

TEMPERATURES = {"北京": 12, "上海": 18}


def get_weather(city: str) -> int:
    """返回城市今天的气温（摄氏度）。"""
    if city not in TEMPERATURES:
        raise ValueError(f"没有 {city} 的天气数据")
    return TEMPERATURES[city]


def add(a: float, b: float) -> float:
    """两数相加。"""
    return a + b


def main() -> None:
    llm = ScriptedLLM([
        request_tools(
            tool_call("call_1", "get_weather", {"city": "北京"}),
            tool_call("call_2", "get_weather", {"city": "上海"}),
            content="我先分别查询两个城市的气温。",
        ),
        request_tools(tool_call("call_3", "add", {"a": 12, "b": 18})),
        final_answer("北京 12°C，上海 18°C，加起来是 30°C。"),
    ])
    result = run_agent(llm, {"get_weather": get_weather, "add": add}, "北京和上海今天的气温加起来是多少度？")
    for i, m in enumerate(result.messages):
        print(i, m)
    print(f"\n最终回复（共 {result.steps} 步）：{result.final_text}")


if __name__ == "__main__":
    main()
