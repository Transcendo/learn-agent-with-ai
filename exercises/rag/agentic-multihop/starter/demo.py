"""Agentic 多跳检索闭环演示脚本。

运行方式：python3 demo.py
对比单跳 BM25 检索与 Agentic 多跳检索闭环在 6 个典型场景上的表现，并打印逐跳轨迹。
"""

from __future__ import annotations

from typing import List

from agentic_rag import MultihopResult, run_agentic_rag
from corpus import BM25Retriever, CORPUS, DEMO_SCENARIOS, ScriptedReasoner


def _print_result(title: str, result: MultihopResult, single_hop_ids: List[str]) -> None:
    print("=" * 78)
    print(f"场景：{title}")
    print(f"问题：{result.question}")
    print(f"单跳直搜 Top-3：{single_hop_ids}")
    print("-" * 78)
    for rec in result.trace:
        status = "充分 ✓" if rec.sufficient else "不足 ✗"
        print(f"  [Hop {rec.hop}] 状态={status} | 查询={rec.queries}")
        print(f"          新入池文档={rec.new_doc_ids}")
        print(f"          判定原因={rec.reason}")
        if rec.rewritten_query:
            print(f"          下一跳改写={rec.rewritten_query}")
    print("-" * 78)
    pool_summary = [f"{c.doc_id}(hop={c.found_at_hop}, score={c.score:.2f})" for c in result.evidence]
    print(f"结束原因：{result.stop_reason} | 实际跳数：{result.hops_used} | 是否拒答：{result.abstained}")
    print(f"证据池（去重后 {len(result.evidence)} 条）：{pool_summary}")
    print(f"有效引用：{result.citations}")
    print(f"最终输出：{result.answer}")


def main() -> None:
    retriever = BM25Retriever(CORPUS)
    reasoner = ScriptedReasoner()

    print(f"已加载企业知识库：{len(CORPUS)} 篇文档\n")
    for item in DEMO_SCENARIOS:
        reasoner.reset_stats()
        single_hop_ids = [c.doc_id for c in retriever.search(item["question"], top_k=3)]
        result = run_agentic_rag(
            question=item["question"],
            retriever=retriever,
            reasoner=reasoner,
            max_hops=item["max_hops"],
            top_k=3,
        )
        _print_result(item["name"], result, single_hop_ids)
        print()


if __name__ == "__main__":
    main()
