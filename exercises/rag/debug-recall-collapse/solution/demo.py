"""离线 RAG Recall@5 排障诊断脚本。

用法：
  python3 demo.py          # 打印分维度与整体 Recall@5 汇总
  python3 demo.py -v       # 额外打印每条失败/命中用例的改写结果、BM25/Dense 候选与 Top-3 片段
"""
from __future__ import annotations

import argparse
from typing import Dict

from corpus import DOCS, SERVICE_ENTITIES
from eval_queries import EVAL_CASES
from pipeline import RAGPipeline, evaluate_pipeline

SLA_THRESHOLD = 0.85

CATEGORY_LABELS: Dict[str, str] = {
    "baseline_prose": "单轮正文基线 (baseline_prose)",
    "table_and_code": "表格与代码块 (table_and_code)",
    "hybrid_exact_code": "精确码混合检索 (hybrid_exact_code)",
    "multi_turn_coref": "多轮指代与切换 (multi_turn_coref)",
}


def main() -> None:
    parser = argparse.ArgumentParser(description="运行 CloudMesh 离线 RAG Recall@5 诊断")
    parser.add_argument("-v", "--verbose", action="store_true", help="输出逐题检索 trace 详情")
    args = parser.parse_args()

    pipeline = RAGPipeline(DOCS, known_entities=SERVICE_ENTITIES)
    report = evaluate_pipeline(pipeline, EVAL_CASES, k=5)

    print("=" * 72)
    print("CloudMesh RAG Pipeline Recall@5 诊断报告")
    print(f"语料文档数: {len(DOCS)}  |  切分总块数: {len(pipeline.chunks)}  |  评测查询数: {report['total_cases']}")
    print("=" * 72)
    print()

    print(f"{'ID':<5} {'类别':<18} {'结果':<10} {'查询'}")
    print("-" * 72)
    for item in report["cases"]:
        status = f"HIT  #{item['hit_rank']}" if item["recall"] >= 1.0 else "MISS"
        q_preview = item["query"]
        if len(q_preview) > 36:
            q_preview = q_preview[:35] + "…"
        print(f"{item['case_id']:<5} {item['category']:<18} {status:<10} {q_preview}")
        if args.verbose:
            if item["rewritten_query"] != item["query"]:
                print(f"      rewritten : {item['rewritten_query']}")
            print(f"      bm25 top5 : {item['bm25_top']}")
            print(f"      dense top5: {item['dense_top']}")
            print(f"      fused top5: {item['top_chunk_ids']}")
            if item["top_chunks"]:
                snippet = item["top_chunks"][0].text.replace("\n", " ")[:90]
                print(f"      top1 text : {snippet}")
            print()

    print()
    print("分维度 Recall@5 汇总：")
    print("-" * 72)
    for cat in ("baseline_prose", "table_and_code", "hybrid_exact_code", "multi_turn_coref"):
        stat = report["by_category"][cat]
        label = CATEGORY_LABELS.get(cat, cat)
        hits = int(round(stat["hits"]))
        total = stat["total"]
        flag = "OK" if stat["recall"] >= 0.85 else "ALERT"
        print(f"  {label:<38} : {stat['recall']:.2f}  ({hits}/{total})  [{flag}]")

    print("-" * 72)
    overall = report["overall_recall"]
    total_hits = int(round(report["total_hits"]))
    total_cases = report["total_cases"]
    verdict = "PASS (>= 0.85)" if overall >= SLA_THRESHOLD else "P1 ALERT (< 0.85)"
    print(f"  {'Overall Recall@5':<38} : {overall:.2f}  ({total_hits}/{total_cases})  [{verdict}]")
    print("=" * 72)


if __name__ == "__main__":
    main()
