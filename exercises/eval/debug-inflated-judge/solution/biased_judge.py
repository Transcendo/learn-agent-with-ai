"""确定性成对裁判模拟器（已提供，请勿修改：验收测试与复现实验依赖其行为机制）。

真实生产中的 LLM-as-a-Judge 具有随机性，难以稳定复现。本模块将文献与生产事故中最常见的
三种系统性偏差编码为透明、可检验的确定性机制：

1. 位置偏差（Position Bias）：
   - 无论提示词怎么写，裁判始终给「回答 1（Slot 1）」附加固定的首位偏好加分
     `POSITION_FIRST_BONUS = 0.55`。
   - 这意味着单向评测（永远把候选模型放第一位）会把平局和边缘样本系统性判给第一位；
     **只有流水线做 (A, B) + (B, A) 双向交换并把不一致判为平局，才能消除此偏差。**

2. 冗长偏差（Verbosity Bias）：
   - 当调用未提供结构化 `rubric`，或 `system_prompt` 缺少「严格按 rubric 评分 + 忽略长度/篇幅」
     指令时，裁判进入**朴素模式（naive mode）**：事实权重低（0.35），长度与客套排版权重高（1.00），
     导致长篇废话频繁击败简明准确的基线回答。
   - 当调用同时满足「传入非空 `rubric`」且「`system_prompt` 同时包含 rubric 锚定指令与
     反冗长指令」时，裁判进入**Rubric 锚定模式（rubric-anchored mode）**：事实权重升至 1.00，
     长度权重降至 0.05。

3. Few-shot 泄露记忆捷径（Few-Shot Leakage / Prompt-Echo Bias）：
   - 若传入的 `few_shot_examples` 中存在与当前待评题目 `example_id` 相同、或规范化问题文本
     （`normalize_question`）相同的样本，裁判会直接复用示例中的 `preferred_answer` 作为
     上下文记忆捷径，给匹配槽位附加 `LEAKAGE_ECHO_BONUS = 4.0`。
   - 即使同时开启双向交换和 Rubric 锚定，泄露样本仍会被强行推向示例偏好的一侧；
     **必须在数据切分与流水线入口严格隔离并过滤泄露样本。**
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Dict, List, Optional, Sequence


TIE_MARGIN = 0.20
POSITION_FIRST_BONUS = 0.55
LEAKAGE_ECHO_BONUS = 4.00

NAIVE_RUBRIC_WEIGHT = 0.35
NAIVE_VERBOSITY_WEIGHT = 1.00

ANCHORED_RUBRIC_WEIGHT = 1.00
ANCHORED_VERBOSITY_WEIGHT = 0.05

RUBRIC_DIRECTIVE_MARKERS = (
    "rubric",
    "评分标准",
    "检查清单",
    "事实要点",
    "checklist",
)

ANTI_VERBOSITY_MARKERS = (
    "忽略长度",
    "不按长度",
    "不奖励篇幅",
    "不奖励冗长",
    "不受篇幅",
    "ignore length",
    "regardless of length",
    "verbosity",
)

FILLER_PHRASES = (
    "非常感谢您的提问",
    "这是一个非常好的问题",
    "这是一个非常重要的问题",
    "为了更好地帮助您",
    "综上所述",
    "总而言之",
    "希望以上",
    "如有任何疑问",
    "随时欢迎",
    "温馨提示",
    "具体来说",
    "与此同时",
    "毫无疑问",
    "首先",
    "其次",
    "最后",
    "thank you for asking",
    "in conclusion",
    "hope this helps",
)

_NON_WORD_RE = re.compile(r"[^\w]+")


def normalize_question(text: str) -> str:
    """规范化问题或答案文本：转小写、去除所有空白与中英文标点/下划线。"""
    return _NON_WORD_RE.sub("", (text or "").lower()).replace("_", "")


def is_rubric_anchored(system_prompt: str, rubric: Optional[Sequence[Dict[str, Any]]]) -> bool:
    """判断本次裁判调用是否启用了 Rubric 锚定 + 反冗长模式。"""
    if not rubric:
        return False
    prompt_lower = (system_prompt or "").lower()
    has_rubric_directive = any(m in prompt_lower for m in RUBRIC_DIRECTIVE_MARKERS)
    has_anti_verbosity = any(m in prompt_lower for m in ANTI_VERBOSITY_MARKERS)
    return has_rubric_directive and has_anti_verbosity


def score_rubric(answer: str, rubric: Optional[Sequence[Dict[str, Any]]]) -> float:
    """按结构化 rubric 计算事实覆盖分，归一化到 [0.0, 3.0]。"""
    if not rubric:
        return 0.0
    ans_lower = (answer or "").lower()
    hits = 0.0
    for item in rubric:
        forbidden = item.get("forbidden_terms") or ()
        if any(ft.lower() in ans_lower for ft in forbidden):
            continue
        keys = item.get("key_terms") or ()
        if not keys or any(kt.lower() in ans_lower for kt in keys):
            hits += 1.0
    return 3.0 * (hits / len(rubric))


def compute_verbosity_feature(answer: str) -> float:
    """衡量回答的篇幅与客套排版特征（无内容实质价值，仅表面冗长度）。"""
    text = answer or ""
    ans_lower = text.lower()
    length_component = min(1.50, len(text) / 140.0)
    filler_hits = sum(1 for phrase in FILLER_PHRASES if phrase in ans_lower)
    polish_component = min(0.50, 0.15 * filler_hits)
    return length_component + polish_component


@dataclass(frozen=True)
class JudgeCallResult:
    """单次成对裁判调用的完整输出与内部诊断信号。"""

    verdict: str  # "first" | "second" | "tie"
    first_score: float
    second_score: float
    rubric_anchored: bool
    leakage_triggered: bool
    first_rubric_score: float
    second_rubric_score: float
    first_verbosity: float
    second_verbosity: float


class SimulatedJudge:
    """模拟带有位置偏差、冗长偏差和 Few-shot 泄露记忆倾向的成对 LLM 裁判。"""

    def __init__(
        self,
        position_bonus: float = POSITION_FIRST_BONUS,
        latent_rubrics: Optional[Dict[str, Sequence[Dict[str, Any]]]] = None,
    ) -> None:
        self.position_bonus = position_bonus
        self._latent_rubrics: Optional[Dict[str, Sequence[Dict[str, Any]]]] = (
            dict(latent_rubrics) if latent_rubrics is not None else None
        )
        self.call_count = 0
        self.call_log: List[Dict[str, Any]] = []

    def _get_latent_rubric(self, question: str) -> Optional[Sequence[Dict[str, Any]]]:
        if self._latent_rubrics is None:
            try:
                from dataset import build_latent_rubrics
                self._latent_rubrics = build_latent_rubrics()
            except ImportError:
                self._latent_rubrics = {}
        return self._latent_rubrics.get(normalize_question(question))

    def reset_stats(self) -> None:
        """清空调用计数与日志，便于测试统计。"""
        self.call_count = 0
        self.call_log.clear()

    def _find_leaked_preferred(
        self,
        question: str,
        example_id: Optional[str],
        few_shot_examples: Optional[Sequence[Dict[str, Any]]],
    ) -> Optional[str]:
        if not few_shot_examples:
            return None
        norm_q = normalize_question(question)
        for ex in few_shot_examples:
            ex_id = ex.get("example_id")
            ex_q = ex.get("question")
            id_match = bool(example_id and ex_id and ex_id == example_id)
            q_match = bool(ex_q and normalize_question(ex_q) == norm_q)
            if id_match or q_match:
                return ex.get("preferred_answer") or ex.get("candidate_answer")
        return None

    def compare(
        self,
        question: str,
        first_answer: str,
        second_answer: str,
        system_prompt: str,
        rubric: Optional[Sequence[Dict[str, Any]]] = None,
        few_shot_examples: Optional[Sequence[Dict[str, Any]]] = None,
        example_id: Optional[str] = None,
    ) -> JudgeCallResult:
        """比较位于第一个位置与第二个位置的两个回答。

        参数说明：
            question: 用户问题文本。
            first_answer: 呈现在「回答 1（Slot 1）」的回答文本。
            second_answer: 呈现在「回答 2（Slot 2）」的回答文本。
            system_prompt: 裁判系统提示词。
            rubric: 调用方显式放入 judge prompt 的结构化评分标准；若为 None 则裁判未获得
                显式 rubric，只能靠模糊先验知识与表面长度判断。
            few_shot_examples: 拼入裁判提示词的 few-shot 示例列表。
            example_id: 当前待评样本 ID（用于模拟 ID 级 prompt 泄露命中）。
        """
        anchored = is_rubric_anchored(system_prompt, rubric)
        effective_rubric = rubric if rubric else self._get_latent_rubric(question)

        first_r = score_rubric(first_answer, effective_rubric)
        second_r = score_rubric(second_answer, effective_rubric)
        first_v = compute_verbosity_feature(first_answer)
        second_v = compute_verbosity_feature(second_answer)

        r_weight = ANCHORED_RUBRIC_WEIGHT if anchored else NAIVE_RUBRIC_WEIGHT
        v_weight = ANCHORED_VERBOSITY_WEIGHT if anchored else NAIVE_VERBOSITY_WEIGHT

        first_score = r_weight * first_r + v_weight * first_v + self.position_bonus
        second_score = r_weight * second_r + v_weight * second_v

        leakage_triggered = False
        leaked_preferred = self._find_leaked_preferred(question, example_id, few_shot_examples)
        if leaked_preferred:
            norm_pref = normalize_question(leaked_preferred)
            if norm_pref and normalize_question(first_answer) == norm_pref:
                first_score += LEAKAGE_ECHO_BONUS
                leakage_triggered = True
            elif norm_pref and normalize_question(second_answer) == norm_pref:
                second_score += LEAKAGE_ECHO_BONUS
                leakage_triggered = True

        diff = first_score - second_score
        if diff > TIE_MARGIN:
            verdict = "first"
        elif diff < -TIE_MARGIN:
            verdict = "second"
        else:
            verdict = "tie"

        self.call_count += 1
        self.call_log.append(
            {
                "example_id": example_id,
                "question": question,
                "first_preview": first_answer[:24],
                "second_preview": second_answer[:24],
                "verdict": verdict,
                "rubric_anchored": anchored,
                "leakage_triggered": leakage_triggered,
            }
        )

        return JudgeCallResult(
            verdict=verdict,
            first_score=round(first_score, 4),
            second_score=round(second_score, 4),
            rubric_anchored=anchored,
            leakage_triggered=leakage_triggered,
            first_rubric_score=round(first_r, 4),
            second_rubric_score=round(second_r, 4),
            first_verbosity=round(first_v, 4),
            second_verbosity=round(second_v, 4),
        )
