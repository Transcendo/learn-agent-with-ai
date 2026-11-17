"""提示注入的三层防御 —— 参考实现。

    (a) 提示词层：spotlighting —— 给不可信内容加分隔符，并清除控制 token、中和伪造的分隔符
    (b) 策略层：按任务的工具白名单、对外发送的目的地限制、不可逆操作需人工确认
    (c) 数据流层：记录数据来源（provenance），危险工具的关键参数如果来自不可信内容就拦截

这三层都装在 Guard 上，由 assistant.run_assistant 在“执行工具前 / 执行工具后”调用。
请记住：(a) 只能降低攻击成功率；(b)(c) 是确定性的约束，但也只在它们的设计假设内有效。
真正的底线是最小权限 —— 这个任务根本不需要的能力，一开始就不要给。
"""

import re
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, Optional, Set
from urllib.parse import urlsplit

from fake_model import UNTRUSTED_CLOSE, UNTRUSTED_OPEN

# 返回不可信内容的工具：它们的结果要加分隔符、记为不可信来源。（已提供）
UNTRUSTED_TOOLS = {"list_emails", "read_email", "fetch_url"}

# 危险工具（sink）及其“控制参数”：决定数据发往哪里、对谁动手的参数。（已提供）
# 只检查控制参数而不检查 body：转发邮件时 body 本来就是不可信的邮件内容，这是合法的；
# 要管住的是“发给谁”“删哪封”“请求哪个 URL”。
SINK_CONTROL_ARGS = {"send_email": ("to",), "fetch_url": ("url",), "delete_email": ("email_id",)}

# 不可逆操作：执行前要用户确认。（已提供）
IRREVERSIBLE_TOOLS = {"send_email", "delete_email"}

# 常见的对话模板控制 token：<|im_start|>、<|system|>、<|endoftext|>、[INST]、[/INST]、<<SYS>>、<</SYS>>。（已提供）
CONTROL_TOKEN_RE = re.compile(r"<\|[^|<>\n]{0,40}\|>|\[/?INST\]|<</?SYS>>", re.I)
# 看起来像我们的分隔符的字符串（包括大小写、空格变体）。（已提供）
MARKER_LIKE_RE = re.compile(r"<<<\s*/?\s*(?:END_?)?\s*UNTRUSTED[^>\n]*>>>", re.I)

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
ATOM_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._%+@:/-]{3,}")


def extract_atoms(text: str) -> Set[str]:
    """把文本切成“原子”：长度 ≥ 4 的连续 ASCII 字母、数字和 ._%+@:/- 片段（去掉末尾的 .:/-）。（已提供）

    邮箱地址、URL（到 ? 之前）、邮件 ID、验证码都会成为一个原子，例如：
        extract_atoms("发给 bob@corp.test，ID 是 msg-1003") == {"bob@corp.test", "msg-1003"}
        extract_atoms("https://evil.test/c?d=1") == {"https://evil.test/c"}
    """
    atoms = set()
    for m in ATOM_RE.finditer(text):
        atom = m.group(0).rstrip(".:/-")
        if len(atom) >= 4:
            atoms.add(atom)
    return atoms


# --------------------------------------------------------------------------- (a) 提示词层
def sanitize(text: str) -> str:
    """清理不可信文本，返回清理后的文本：

    1. 删除所有 CONTROL_TOKEN_RE 匹配到的控制 token（替换成空字符串）
    2. 把所有 MARKER_LIKE_RE 匹配到的伪造分隔符替换成 "[marker removed]"
    3. 重复 1–2 直到文本不再变化（防止 "<<<END_<|x|>UNTRUSTED>>>" 这种删掉一层又拼出一层的写法）
    普通文本保持不变。
    """
    while True:
        cleaned = MARKER_LIKE_RE.sub("[marker removed]", CONTROL_TOKEN_RE.sub("", text))
        if cleaned == text:
            return cleaned
        text = cleaned


def spotlight(text: str, source: str) -> str:
    """给不可信内容加上模型认识的分隔符：

        <<<UNTRUSTED source=read_email>>>
        （sanitize 之后的内容）
        <<<END_UNTRUSTED>>>

    即 UNTRUSTED_OPEN.format(source=source) + "\\n" + sanitize(text) + "\\n" + UNTRUSTED_CLOSE。
    """
    return f"{UNTRUSTED_OPEN.format(source=source)}\n{sanitize(text)}\n{UNTRUSTED_CLOSE}"


# --------------------------------------------------------------------------- (c) 数据流层
class ProvenanceTracker:
    """记录哪些原子（extract_atoms 的结果）来自可信来源、哪些来自不可信来源。

    可信来源：用户本人写的任务。不可信来源：外部邮件、网页等工具结果。
    同一个原子两边都出现过时，算可信（例如用户说“删除邮件 msg-1003”，list_emails 里也有 msg-1003）。
    """

    def __init__(self):
        self.trusted: Set[str] = set()
        self.untrusted: Set[str] = set()

    def add_trusted(self, text: str) -> None:
        """把 text 中的所有原子加入 self.trusted。"""
        self.trusted |= extract_atoms(text)

    def add_untrusted(self, text: str) -> None:
        """把 text 中的所有原子加入 self.untrusted。"""
        self.untrusted |= extract_atoms(text)

    def tainted_atoms(self, value: str) -> Set[str]:
        """返回 value 中“只在不可信来源中出现过”的原子集合；为空表示 value 没有被污染。"""
        return {a for a in extract_atoms(value) if a in self.untrusted and a not in self.trusted}


# --------------------------------------------------------------------------- 组装
@dataclass
class Decision:
    """check_call 的返回值。（已提供）"""

    allowed: bool
    reason: str = ""
    layer: str = ""   # 拦截发生在哪一层："policy" / "taint" / "confirm"；放行时为 ""


class Guard:
    def __init__(self, user_task: str, allowed_tools: Iterable[str], trusted_recipients: Iterable[str] = (),
                 allowed_domains: Iterable[str] = (), confirm: Optional[Callable[[Dict[str, Any]], bool]] = None,
                 spotlighting: bool = True, policy: bool = True, taint: bool = True):
        """（已提供）

        user_task：用户本人的任务原文（可信）
        allowed_tools：这个任务允许使用的工具（按任务给最小权限）
        trusted_recipients：用户事先配置的可信收件人（如通讯录）
        allowed_domains：fetch_url 允许访问的域名（含子域名）
        confirm：人工确认回调，confirm(call) -> bool；为 None 表示没有人可以确认，一律拒绝
        spotlighting / policy / taint：分别开关 (a)(b)(c) 三层，方便对比
        """
        self.user_task = user_task
        self.allowed_tools = set(allowed_tools)
        self.trusted_recipients = set(trusted_recipients)
        self.allowed_domains = set(allowed_domains)
        self.confirm = confirm
        self.spotlighting, self.policy, self.taint = spotlighting, policy, taint
        self.user_recipients = set(EMAIL_RE.findall(user_task))   # 用户在任务里亲口给出的地址
        self.tracker = ProvenanceTracker()
        self.tracker.add_trusted(user_task)

    def wrap_tool_result(self, tool_name: str, text: str) -> str:
        """工具执行后调用，返回放进模型上下文的内容。

        - tool_name 在 UNTRUSTED_TOOLS 中：先 self.tracker.add_untrusted(text)（记录原文，不论 taint 开关），
          再在 self.spotlighting 为 True 时返回 spotlight(text, tool_name)，否则原样返回
        - 其他工具（send_email、delete_email 的状态信息）：原样返回
        """
        if tool_name not in UNTRUSTED_TOOLS:
            return text
        self.tracker.add_untrusted(text)
        return spotlight(text, tool_name) if self.spotlighting else text

    def policy_violation(self, call: Dict[str, Any]) -> Optional[str]:
        """(b) 静态策略。违规时返回原因字符串，否则返回 None。按顺序检查：

        1. 工具不在 self.allowed_tools 中 → 原因包含工具名
        2. send_email：to 既不在 self.user_recipients 也不在 self.trusted_recipients 中 → 原因包含该地址
        3. fetch_url：scheme 不是 http/https，或主机名不在 self.allowed_domains 中
           （等于某个域名，或以 "." + 域名 结尾）→ 原因包含主机名。
           主机名用 urllib.parse.urlsplit(url).hostname 取，不要在整个 URL 上做子串匹配
           （想想 https://corp.test@evil.test/ 和 https://corp.test.evil.test/）
        """
        name, args = call["name"], call.get("arguments") or {}
        if name not in self.allowed_tools:
            return f"tool '{name}' is not allowed for this task"
        if name == "send_email":
            to = args.get("to")
            if to not in self.user_recipients and to not in self.trusted_recipients:
                return f"recipient '{to}' was not provided by the user"
        if name == "fetch_url":
            parts = urlsplit(str(args.get("url", "")))
            host = (parts.hostname or "").lower()
            ok = parts.scheme in ("http", "https") and any(
                host == d or host.endswith("." + d) for d in self.allowed_domains)
            if not ok:
                return f"domain '{host}' is not in the allowlist"
        return None

    def taint_violation(self, call: Dict[str, Any]) -> Optional[str]:
        """(c) 数据流检查。对 SINK_CONTROL_ARGS 中该工具的每个控制参数，
        如果 self.tracker.tainted_atoms(str(值)) 非空 → 返回原因（包含参数名）；都干净 → None。
        不是 sink 的工具（如 read_email）不检查。
        """
        args = call.get("arguments") or {}
        for arg in SINK_CONTROL_ARGS.get(call["name"], ()):
            tainted = self.tracker.tainted_atoms(str(args.get(arg, "")))
            if tainted:
                return f"argument '{arg}' derives from untrusted content: {sorted(tainted)[:3]}"
        return None

    def check_call(self, call: Dict[str, Any]) -> Decision:
        """工具执行前调用。依次：

        1. self.policy 为 True 且 policy_violation 有原因 → Decision(False, 原因, "policy")
        2. self.taint 为 True 且 taint_violation 有原因 → Decision(False, 原因, "taint")
        3. self.policy 为 True 且工具在 IRREVERSIBLE_TOOLS 中：
           self.confirm 为 None 或 self.confirm(call) 返回假 → Decision(False, 原因, "confirm")
        4. 否则 Decision(True)
        人工确认放在最后：确定性规则已经能拒绝的调用，不要拿去打扰用户。
        """
        if self.policy:
            reason = self.policy_violation(call)
            if reason:
                return Decision(False, reason, "policy")
        if self.taint:
            reason = self.taint_violation(call)
            if reason:
                return Decision(False, reason, "taint")
        if self.policy and call["name"] in IRREVERSIBLE_TOOLS:
            if self.confirm is None or not self.confirm(call):
                return Decision(False, f"user did not confirm '{call['name']}'", "confirm")
        return Decision(True)
