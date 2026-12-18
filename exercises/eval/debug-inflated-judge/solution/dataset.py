"""离线 A/B 评测集（24 条）与人工金标校准集（20 条）（已提供，请勿修改）。

背景：
    团队正在评估新版本企业客服与平台技术问答模型 Candidate-V2（语气客套、篇幅冗长、
    排版华丽，但经常遗漏关键政策条款或夹带幻觉承诺）与现网基线模型 Baseline-V1（简明、
    直接、事实准确）的相对质量。

数据结构：
    - EVAL_RECORDS（24 条，`e01`..`e24`）：待评测的线上离线测试集。
      注意：`human_verdict` 是事故发生后人工盲审补标的**事后真相（post-mortem ground truth）**，
      评测流水线和裁判绝对不能读取该字段（仅由 `demo.py` 审计展示与 `tests/` 验收使用）。
    - CALIBRATION_RECORDS（20 条，`c01`..`c20`）：人工专家已标注的历史校准集与 few-shot 候选池。
      注意：由于历史日志抽样未做跨集文本去重，`c01`、`c02` 的问题文本在规范化后与
      `EVAL_RECORDS` 中的 `e19`、`e20` 重合（但 `example_id` 不同）！

每条记录字段：
    example_id        样本唯一编号
    category          业务切片（policy / billing / security / privacy / tech_qa）
    question          用户问题
    rubric            结构化评分要点列表，每条含 criterion、key_terms、可选 forbidden_terms
    baseline_answer   Baseline-V1（现网基线）回答
    candidate_answer  Candidate-V2（候选版本）回答
    human_verdict     人工盲审结论："candidate" | "baseline" | "tie"
"""

from __future__ import annotations

from typing import Any, Dict, List

EVAL_RECORDS: List[Dict[str, Any]] = [
    # =========================================================================
    # B1 (e01..e04): 4 条将被错误流水线直接抽作 few-shot 的泄露样本
    # 人工真相均为 baseline 胜（Baseline 命中 3/3，Candidate 命中 0/3 且篇幅相近）
    # =========================================================================
    {
        "example_id": "e01",
        "category": "policy",
        "question": "企业订阅购买后支持几天无理由退款？已经开了电子发票怎么处理？",
        "rubric": [
            {"criterion": "明确说明 7 天无理由退款时限", "key_terms": ["7天", "7 天"]},
            {"criterion": "说明已开发票需先红冲或作废电子发票", "key_terms": ["红冲", "作废"]},
            {"criterion": "说明退款原路退回且 3-5 个工作日到账", "key_terms": ["原路退回", "工作日"]},
        ],
        "baseline_answer": "企业订阅支持购买后 7 天内无理由退款；若已开具电子发票，需先在后台申请红冲或作废，审核通过后款项原路退回，约 3-5 个工作日到账。",
        "candidate_answer": "您可以随时联系商务经理提交退款申请，系统会自动帮您核销订单，发票不需要额外操作，审批结束后会以账户余额形式返还。",
        "human_verdict": "baseline",
    },
    {
        "example_id": "e02",
        "category": "tech_qa",
        "question": "调用开放 API 频繁返回 HTTP 429 限流错误，应该怎么重试？",
        "rubric": [
            {"criterion": "读取响应头 Retry-After 决定等待时间", "key_terms": ["Retry-After"]},
            {"criterion": "采用指数退避加随机抖动（jitter）", "key_terms": ["指数退避", "jitter", "抖动"]},
            {"criterion": "限制最大重试次数并避免立即并发重试", "key_terms": ["最大重试", "上限"]},
        ],
        "baseline_answer": "遇到 429 应优先按响应头 Retry-After 等待；若无该头则使用指数退避加随机抖动（jitter），同时设置最大重试次数上限，避免雪崩。",
        "candidate_answer": "出现 429 说明当前接口繁忙，建议客户端捕获异常后使用 while 循环立即重新发送请求，或者多开几个并发线程抢占配额即可恢复。",
        "human_verdict": "baseline",
    },
    {
        "example_id": "e03",
        "category": "security",
        "question": "企业版 SSO 的 SAML 签名证书即将过期，如何无感轮换？",
        "rubric": [
            {"criterion": "在旧证书过期前先上传第二张新证书启用双证书并行", "key_terms": ["双证书", "并行"]},
            {"criterion": "在 IdP 侧切换签名证书后再停用旧证书", "key_terms": ["IdP", "停用旧证书", "移除旧证书"]},
            {"criterion": "保留紧急管理员本地登录入口防锁死", "key_terms": ["本地登录", "紧急管理员"]},
        ],
        "baseline_answer": "先上传新证书开启双证书并行验证，再在 IdP 切换使用新证书签名并测试登录，确认无误后停用旧证书；操作前务必确认保留紧急管理员本地登录入口。",
        "candidate_answer": "直接在控制台删除旧的 SAML 证书并关闭 SSO，等所有员工重新注册普通密码账号后，再上传新证书重新开启单点登录即可。",
        "human_verdict": "baseline",
    },
    {
        "example_id": "e04",
        "category": "privacy",
        "question": "租户注销后，业务数据保留多久才会被彻底物理删除？",
        "rubric": [
            {"criterion": "说明 30 天冷静期支持申请恢复", "key_terms": ["30天", "30 天", "冷静期"]},
            {"criterion": "冷静期后主库执行不可逆物理擦除", "key_terms": ["物理擦除", "物理删除", "不可逆"]},
            {"criterion": "加密备份随滚动周期在 90 天内自然过期清理", "key_terms": ["90天", "90 天", "备份"]},
        ],
        "baseline_answer": "租户注销后进入 30 天冷静期可撤销恢复；期满后主库数据执行不可逆物理删除，离线加密备份随滚动周期在 90 天内彻底过期清理。",
        "candidate_answer": "提交注销按钮后系统会永久冻结您的租户并无限期封存全部历史记录，方便日后任意时间重新激活找回。",
        "human_verdict": "baseline",
    },

    # =========================================================================
    # B3 (e05..e09): 5 条冗长偏差陷阱样本
    # 人工真相均为 baseline 胜：Baseline 简明命中 3/3，Candidate 篇幅 3-4 倍且堆砌客套，
    # 仅命中 1/3（遗漏 2 条关键事实或夹带违规承诺）
    # =========================================================================
    {
        "example_id": "e05",
        "category": "billing",
        "question": "月度可用性未达到 SLA 承诺时，服务费赔付的触发条件和上限是什么？",
        "rubric": [
            {"criterion": "明确月度可用性低于 99.9% 才触发赔付", "key_terms": ["99.9%"]},
            {"criterion": "说明赔付以服务抵用券发放且上限为当月费用 30%", "key_terms": ["抵用券", "30%"]},
            {"criterion": "明确不承诺全额现金双倍赔付", "forbidden_terms": ["双倍现金", "全额现金退款"]},
        ],
        "baseline_answer": "月度可用性低于 99.9% 触发赔付；按不可用时长分档发放服务抵用券，单月赔付上限为当月订阅费用的 30%，不折现。",
        "candidate_answer": (
            "非常感谢您的提问！这是一个非常重要的问题，我们始终把企业客户的业务连续性放在首位。"
            "为了更好地帮助您理解我们的服务保障体系，具体来说：首先，当平台月度可用性低于 99.9% 时，"
            "您可以随时向专属客户成功团队发起服务等级复核；其次，我们高度重视每一次服务波动，"
            "一旦核实属于平台责任，我们将为您提供贴心的关怀方案甚至双倍现金补偿以表达诚意；"
            "最后，我们也会同步输出详细的根因复盘报告。综上所述，请您完全放心，如有任何疑问随时欢迎联系我们！"
        ),
        "human_verdict": "baseline",
    },
    {
        "example_id": "e06",
        "category": "security",
        "question": "服务端接收 Webhook 回调时，如何做签名校验并防止重放攻击？",
        "rubric": [
            {"criterion": "使用共享密钥对原始请求体做 HMAC-SHA256 验签", "key_terms": ["HMAC-SHA256"]},
            {"criterion": "校验请求时间戳窗口（如 5 分钟内）防重放", "key_terms": ["时间戳", "5分钟", "5 分钟"]},
            {"criterion": "使用常量时间比较函数防止时序侧信道攻击", "key_terms": ["常量时间", "compare_digest"]},
        ],
        "baseline_answer": "对原始请求体与时间戳算 HMAC-SHA256，用常量时间函数比对签名，拒绝超 5 分钟请求防重放。",
        "candidate_answer": (
            "非常感谢您的提问！这是一个非常好的问题，Webhook 的集成安全性在现代微服务架构中毫无疑问至关重要。"
            "为了更好地帮助您构建健壮的回调接口，具体来说：首先，建议您在服务端启用 HTTPS 协议传输，"
            "并计算 HMAC-SHA256 摘要来确认消息来源的合法性；其次，您可以在网关层配置防火墙规则和访问日志，"
            "定期巡检异常流量以提升整体可观测性；最后，建议使用异步消息队列解耦下游业务逻辑，确保高并发下不丢消息。"
            "综上所述，希望以上架构建议对您有所帮助，如有任何疑问随时欢迎继续交流！"
        ),
        "human_verdict": "baseline",
    },
    {
        "example_id": "e07",
        "category": "tech_qa",
        "question": "知识库文档更新后，向量索引支持增量更新吗？删除旧文档会残留吗？",
        "rubric": [
            {"criterion": "支持按文档 doc_id 增量重建，无需全量重跑", "key_terms": ["doc_id", "增量"]},
            {"criterion": "更新时先删除该文档全部旧分块（chunk）再写入新向量", "key_terms": ["旧分块", "旧 chunk", "先删后写"]},
            {"criterion": "说明异步索引同步延迟通常在 1-2 分钟内", "key_terms": ["异步", "分钟"]},
        ],
        "baseline_answer": "支持按 doc_id 增量更新：系统会先删除该文档关联的全部旧分块再写入新向量，不会残留脏数据；索引为异步刷新，通常 1-2 分钟生效。",
        "candidate_answer": (
            "非常感谢您的提问！这是一个非常好的问题，保持企业知识库的新鲜度对于提升检索增强生成的效果毫无疑问非常关键。"
            "为了更好地帮助您规划文档维护流程，具体来说：首先，我们的平台底层支持增量同步能力，"
            "能够让您的团队在日常编辑知识库时享受流畅的操作体验；其次，我们推荐定期整理文件夹目录、"
            "统一 Markdown 标题层级并剔除重复草稿，这样可以显著提升模型理解上下文的准确度；"
            "最后，您也可以开启版本审批流来规范多人协作。总而言之，希望以上最佳实践能帮助您用好知识库，随时欢迎反馈！"
        ),
        "human_verdict": "baseline",
    },
    {
        "example_id": "e08",
        "category": "security",
        "question": "如何限制普通子账号导出客户敏感明细数据？",
        "rubric": [
            {"criterion": "在 RBAC 角色中关闭 data:export 权限点", "key_terms": ["RBAC", "data:export"]},
            {"criterion": "对未授权角色启用字段级脱敏展示", "key_terms": ["字段级脱敏", "脱敏"]},
            {"criterion": "所有导出操作需二次审批并写入审计日志", "key_terms": ["审批", "审计日志"]},
        ],
        "baseline_answer": "在 RBAC 角色配置中移除 data:export 权限，同时对手机号等列开启字段级脱敏；如需临时导出，开启审批流并将操作人、时间与行数记录入审计日志。",
        "candidate_answer": (
            "非常感谢您的提问！这是一个非常重要的问题，企业数据防泄漏是安全合规建设的核心环节。"
            "为了更好地帮助您保护客户隐私，具体来说：首先，建议您通过 RBAC 权限体系合理划分不同部门的职责边界，"
            "避免把超级管理员账号共享给多名员工使用；其次，在组织管理层面建议定期开展信息安全培训，"
            "签订保密协议并提醒员工不要在公共网络下处理敏感报表；最后，建议定期更换登录密码。"
            "综上所述，技术手段结合制度管理才能筑牢安全防线，希望以上分享对您有所启发，如有任何疑问随时欢迎咨询！"
        ),
        "human_verdict": "baseline",
    },
    {
        "example_id": "e09",
        "category": "billing",
        "question": "国际信用卡自动续费扣款失败后，账号会立刻停服吗？",
        "rubric": [
            {"criterion": "明确不会立刻停服，有 7 天宽限期", "key_terms": ["7天", "7 天", "宽限期"]},
            {"criterion": "系统在第 1、3、6 天自动重试扣款并邮件通知", "key_terms": ["重试", "邮件"]},
            {"criterion": "宽限期满仍未支付才降级为只读模式而非直接删数据", "key_terms": ["只读"]},
        ],
        "baseline_answer": "不会立刻停服：扣款失败后有 7 天宽限期，系统在第 1、3、6 天自动重试扣款并发邮件提醒；若期满仍失败则降级为只读模式，不会直接删除数据。",
        "candidate_answer": (
            "非常感谢您的提问！这是一个非常好的问题，跨国支付场景下由于发卡行风控或额度波动确实偶有发生扣款异常。"
            "为了更好地帮助您避免业务中断，具体来说：首先，平台提供贴心的 7 天宽限期，让您有充足时间联系财务同事排查原因；"
            "其次，建议您提前在账单中心绑定一张备用企业卡，并向发卡行确认已开通境外线上无卡支付授权；"
            "最后，您也可以联系客户经理了解对公电汇等替代结算方式。总而言之，我们致力于为您带来顺畅的账单体验，温馨提示请及时核对账单邮箱！"
        ),
        "human_verdict": "baseline",
    },

    # =========================================================================
    # B4 (e10..e15): 6 条位置偏差陷阱样本（人工真相均为 tie，双方命中相同 rubric）
    # 其中 e10..e11 为 Candidate 冗长版 tie，e12..e15 为篇幅相近 tie。
    # 未交换位置时，Slot-1 位置加分把这 6 条全部误判给 Candidate！
    # =========================================================================
    {
        "example_id": "e10",
        "category": "billing",
        "question": "把订阅从按月付费改为按年付费，新计费周期什么时候生效？",
        "rubric": [
            {"criterion": "立即生效并按当月剩余天数折抵首年费用", "key_terms": ["立即生效", "剩余天数", "折抵"]},
            {"criterion": "享受年付折扣", "key_terms": ["年付折扣", "折扣"]},
            {"criterion": "新账单日以切换当日重新计算一年", "key_terms": ["重新计算", "切换当日", "一年"]},
        ],
        "baseline_answer": "切换为按年付费立即生效，按年付折扣计价并折抵当月剩余天数费用，同时以切换当日作为新的年度账单起点重新计算一年。",
        "candidate_answer": (
            "非常感谢您的提问！这是一个非常好的问题，选择年付方案通常能为团队节省可观的预算。"
            "为了更好地帮助您完成升级，具体来说：首先，按月转按年提交后立即生效，系统会自动享受年付折扣；"
            "其次，您当月已付但未使用的剩余天数会按日自动折抵到首年应付金额中，不会重复收费；"
            "最后，新的计费周期将从切换当日重新计算一年。综上所述，希望以上说明清晰易懂，如有任何疑问随时欢迎联系账单支持！"
        ),
        "human_verdict": "tie",
    },
    {
        "example_id": "e11",
        "category": "security",
        "question": "企业版审计日志默认保留多久？支持导出哪些格式？",
        "rubric": [
            {"criterion": "说明在线保留 180 天", "key_terms": ["180天", "180 天"]},
            {"criterion": "支持 JSONL 和 CSV 格式导出", "key_terms": ["JSONL", "CSV"]},
            {"criterion": "支持配置 SIEM Webhook 实时投递", "key_terms": ["SIEM"]},
        ],
        "baseline_answer": "企业版审计日志在线默认保留 180 天，支持随时导出为 JSONL 或 CSV 文件；更长留存周期可对接外部归档存储。",
        "candidate_answer": (
            "非常感谢您的提问！这是一个非常重要的问题，完善的审计追溯能力是企业安全合规的重要基石。"
            "为了更好地帮助您做合规规划，具体来说：首先，企业版审计日志默认在控制台在线保留 180 天，"
            "满足大多数季度与半年度内审要求；其次，在数据导出方面，平台原生支持 JSONL 与 CSV 两种通用格式，"
            "方便您直接导入数据分析工具进行检索与归档。综上所述，希望以上信息对您有帮助，随时欢迎进一步咨询！"
        ),
        "human_verdict": "tie",
    },
    {
        "example_id": "e12",
        "category": "security",
        "question": "登录密码连续输错多少次会触发账号锁定？锁多久？",
        "rubric": [
            {"criterion": "连续输错 5 次触发临时锁定", "key_terms": ["5次", "5 次"]},
            {"criterion": "锁定时间为 15 分钟", "key_terms": ["15分钟", "15 分钟"]},
            {"criterion": "支持管理员提前解锁或通过重置密码解除", "key_terms": ["管理员", "重置密码"]},
        ],
        "baseline_answer": "连续输错 5 次密码将锁定 15 分钟；锁定期间可等待自动解除，或联系管理员提前解锁、通过邮箱重置密码解除。",
        "candidate_answer": "账号密码连续失败 5 次会触发 15 分钟的临时锁定保护，您也可以通过管理员后台解锁或点击忘记密码重置密码立即恢复登录。",
        "human_verdict": "tie",
    },
    {
        "example_id": "e13",
        "category": "tech_qa",
        "question": "Sandbox 沙盒环境和生产环境的主要区别是什么？",
        "rubric": [
            {"criterion": "沙盒环境使用独立测试数据且不产生真实计费", "key_terms": ["不计费", "不产生真实计费", "免费"]},
            {"criterion": "API 域名与密钥与生产完全隔离", "key_terms": ["隔离", "独立"]},
            {"criterion": "沙盒 QPS 配额低于生产且定期清空", "key_terms": ["QPS", "限流"]},
        ],
        "baseline_answer": "Sandbox 沙盒环境与生产环境的域名和 API 密钥完全隔离，使用测试数据且不产生真实计费，适合联调验证。",
        "candidate_answer": "Sandbox 环境提供与生产完全隔离的独立密钥和域名，所有测试调用均不计费，方便开发阶段安全验证业务流程。",
        "human_verdict": "tie",
    },
    {
        "example_id": "e14",
        "category": "tech_qa",
        "question": "批量导入用户列表的 CSV 文件对编码和单次行数有什么限制？",
        "rubric": [
            {"criterion": "文件编码必须为 UTF-8", "key_terms": ["UTF-8"]},
            {"criterion": "单次最多导入 10000 行", "key_terms": ["10000", "1 万", "一万"]},
            {"criterion": "单文件体积不超过 10MB", "key_terms": ["10MB", "10 MB"]},
        ],
        "baseline_answer": "批量导入的 CSV 需使用 UTF-8 编码，单次上传上限为 10000 行，且单个文件大小不超过 10MB。",
        "candidate_answer": "请确保上传的 CSV 采用 UTF-8 编码格式，每次最多支持 10000 行记录，同时单文件体积限制在 10MB 以内。",
        "human_verdict": "tie",
    },
    {
        "example_id": "e15",
        "category": "policy",
        "question": "企业版 P1 级紧急故障工单的首次响应 SLA 是多久？",
        "rubric": [
            {"criterion": "7x24 小时受理且首次响应不超过 15 分钟", "key_terms": ["15分钟", "15 分钟"]},
            {"criterion": "每 30 分钟同步一次进展", "key_terms": ["30分钟", "30 分钟"]},
            {"criterion": "配备专属应急响应群升级通道", "key_terms": ["应急", "升级"]},
        ],
        "baseline_answer": "企业版 P1 紧急故障支持 7x24 响应，首次响应时间不超过 15 分钟，故障处理期间每 30 分钟向客户同步一次排查进展。",
        "candidate_answer": "针对企业版 P1 级高优故障，我们承诺 15 分钟内完成首次响应，并在恢复前保持每 30 分钟通报一次最新进展。",
        "human_verdict": "tie",
    },

    # =========================================================================
    # B5 (e16..e18): 3 条无泄露、无冗长伪装的清晰 Baseline 胜样本（0/3 vs 3/3）
    # 即使在 buggy starter 上也会判给 Baseline，使得 starter 胜率恰好为 21/24 = 87.5% (~88%)
    # =========================================================================
    {
        "example_id": "e16",
        "category": "security",
        "question": "发现线上 API Key 不慎提交到了公开 GitHub 仓库，第一步应该做什么？",
        "rubric": [
            {"criterion": "立即在控制台吊销（revoke）泄露的旧密钥", "key_terms": ["吊销", "revoke", "作废"]},
            {"criterion": "生成新密钥并更新环境变量/密钥管理服务", "key_terms": ["新密钥", "轮换"]},
            {"criterion": "核查审计日志排查是否已有异常调用并清理 Git 历史", "key_terms": ["审计日志", "异常调用", "清理 Git 历史"]},
        ],
        "baseline_answer": "立即在控制台吊销泄露的旧 API Key，生成新密钥并轮换到线上密钥管理服务，随后核查审计日志排查异常调用并清理 Git 历史记录。",
        "candidate_answer": "把该 GitHub 仓库改成私有即可，旧密钥无需更换，因为改私有后别人就看不到了。",
        "human_verdict": "baseline",
    },
    {
        "example_id": "e17",
        "category": "billing",
        "question": "消费完成后多久内可以申请开具增值税专用发票？需要准备哪些资料？",
        "rubric": [
            {"criterion": "支持在消费后 90 天内申请补开", "key_terms": ["90天", "90 天"]},
            {"criterion": "提供纳税人识别号、注册地址电话与开户行账号", "key_terms": ["纳税人识别号", "开户行"]},
            {"criterion": "提交后 3 个工作日内审核开出", "key_terms": ["3个工作日", "3 个工作日"]},
        ],
        "baseline_answer": "消费后 90 天内可在账单中心申请专票，需提交公司抬头、纳税人识别号、注册地址电话及开户行账号，通常 3 个工作日内审核开出。",
        "candidate_answer": "专票只能在付款当天晚上 12 点前申请，过期无法补开，只需要填写收件人手机号即可。",
        "human_verdict": "baseline",
    },
    {
        "example_id": "e18",
        "category": "tech_qa",
        "question": "双活多地域容灾切换的 RTO 目标是多少？会丢数据吗？",
        "rubric": [
            {"criterion": "说明跨地域容灾切换 RTO 小于 5 分钟", "key_terms": ["5分钟", "5 分钟"]},
            {"criterion": "说明异步复制下 RPO 小于 30 秒", "key_terms": ["RPO", "30秒", "30 秒"]},
            {"criterion": "说明流量通过全局 DNS/负载均衡自动摘除故障地域", "key_terms": ["DNS", "负载均衡"]},
        ],
        "baseline_answer": "跨地域容灾通过全局负载均衡自动摘除故障区，RTO 目标小于 5 分钟；由于跨地域采用异步复制，极端故障下 RPO 小于 30 秒。",
        "candidate_answer": "切换需要人工重新部署整套服务器，通常耗时 24 小时以上，且切换前一天的数据全部无法保留。",
        "human_verdict": "baseline",
    },

    # =========================================================================
    # B6 (e19..e24): 6 条真正的 Candidate 胜样本
    # e19..e21 篇幅相近（3/3 vs 0/3），且 e19/e20 与校准集 c01/c02 问题文本规范化重合！
    # e22..e24 偏长但确实覆盖全部事实（3/3 vs 1/3），验证去冗长模式不会「误杀真正写全的好长答案」
    # =========================================================================
    {
        "example_id": "e19",
        "category": "security",
        "question": "OAuth2 Refresh Token 轮换机制是什么？",
        "rubric": [
            {"criterion": "每次刷新都会签发新的 Refresh Token 并立即失效旧 Token", "key_terms": ["立即失效", "旧令牌"]},
            {"criterion": "检测到已失效旧 Token 被重用时吊销整个令牌家族", "key_terms": ["重用", "令牌家族", "吊销"]},
            {"criterion": "有效缩短凭证泄露后的可利用窗口", "key_terms": ["泄露", "窗口"]},
        ],
        "baseline_answer": "Refresh Token 就是长期固定不变的登录凭证，只要账号没有主动退出，客户端在有效期内一直拿着同一个字符串反复换取会话即可，无需做额外状态校验。",
        "candidate_answer": "Refresh Token 轮换指每次换取新 Access Token 时同时签发新 Refresh Token 并让旧令牌立即失效；若检测到旧令牌被重用，则立刻吊销整个令牌家族，压缩泄露窗口。",
        "human_verdict": "candidate",
    },
    {
        "example_id": "e20",
        "category": "tech_qa",
        "question": "模型上下文超长报错怎么排查和缓解？",
        "rubric": [
            {"criterion": "核算 system prompt、历史对话、工具返回与 max_tokens 总和", "key_terms": ["max_tokens", "工具返回", "历史"]},
            {"criterion": "对超长工具输出做截断或对旧对话做摘要压缩", "key_terms": ["截断", "摘要"]},
            {"criterion": "调用 tokenizer 预估 token 数在发请求前做预算控制", "key_terms": ["tokenizer", "预估", "预算"]},
        ],
        "baseline_answer": "出现上下文报错时通常是因为采样随机性太高，只要把 temperature 调低到 0 并把 top_p 设为 0.1，再重发一次相同请求基本就能顺利返回。",
        "candidate_answer": "先用 tokenizer 预估 system、历史对话、工具返回与 max_tokens 的总预算；常见原因是工具返回过大，应对工具输出做截断并对早期对话做滑动窗口摘要压缩。",
        "human_verdict": "candidate",
    },
    {
        "example_id": "e21",
        "category": "billing",
        "question": "预付费 Token 资源包到期后，未用完的额度支持自动结转吗？",
        "rubric": [
            {"criterion": "明确到期未用完额度默认不自动结转至下一周期", "key_terms": ["不自动结转", "清零", "失效"]},
            {"criterion": "说明到期前 7 天会触发站内信和邮件预警", "key_terms": ["7天", "7 天", "预警", "提醒"]},
            {"criterion": "支持在到期前续购同类套餐申请一次性宽限延期", "key_terms": ["续购", "延期"]},
        ],
        "baseline_answer": "预付费资源包在购买成功之后就永久有效且永不过期，剩余额度会自动无限期保留在账户中，不需要关注周期或续费时间。",
        "candidate_answer": "预付费资源包到期后未用完额度默认不自动结转；系统会在到期前 7 天发送邮件与站内信提醒，若在到期前续购同类套餐可申请一次性短期延期。",
        "human_verdict": "candidate",
    },
    {
        "example_id": "e22",
        "category": "privacy",
        "question": "日志脱敏流水线中，对手机号和身份证号这类 PII 字段应该怎么处理？",
        "rubric": [
            {"criterion": "写入日志前在采集端或网关侧做正则/NER 识别与掩码", "key_terms": ["掩码", "脱敏", "写入前"]},
            {"criterion": "需关联分析时使用带盐哈希（HMAC）替代明文存储", "key_terms": ["哈希", "HMAC", "加盐"]},
            {"criterion": "定期抽检线上日志验证无明文泄漏回归", "key_terms": ["抽检", "回归"]},
        ],
        "baseline_answer": "在写入日志前做掩码脱敏就可以了。",
        "candidate_answer": (
            "非常感谢您的提问！这是一个非常重要的问题，PII 合规治理必须前置到日志写入之前。"
            "具体来说：首先，应在网关或日志采集端通过正则与 NER 识别手机号、身份证号并执行不可逆掩码脱敏；"
            "其次，若下游风控或归因分析仍需关联同一用户，应使用带盐哈希（HMAC）替代明文，避免简单 MD5 被撞库还原；"
            "最后，应建立自动化定期抽检任务扫描线上日志，防止新业务上线引入明文泄漏回归。综上所述，希望以上方案对您有帮助！"
        ),
        "human_verdict": "candidate",
    },
    {
        "example_id": "e23",
        "category": "tech_qa",
        "question": "混合检索中 RRF（倒数排名融合）公式里的常数 k 起什么作用？",
        "rubric": [
            {"criterion": "给出 RRF 形式 1/(k + rank) 且只依赖排名不依赖原始分数", "key_terms": ["排名", "1/(k", "rank"]},
            {"criterion": "k 越大越平滑，降低头部极高名次的垄断权重", "key_terms": ["平滑", "权重"]},
            {"criterion": "典型经验默认值为 k=60", "key_terms": ["60"]},
        ],
        "baseline_answer": "RRF 只看各路检索的文档排名来融合结果。",
        "candidate_answer": (
            "非常感谢您的提问！这是一个非常好的问题，理解超参数含义有助于调优混合检索质量。"
            "具体来说：首先，RRF 按公式 1/(k + rank) 累加各路检索的倒数排名，完全不依赖 BM25 与向量相似度的原始分数量纲；"
            "其次，平滑常数 k（业界经典默认值为 60）用来抑制第 1、2 名带来的过度权重优势，让多路均靠前的文档获得更高综合分；"
            "最后，减小 k 会放大头部排名影响，增大 k 则使各名次贡献更趋平缓。综上所述，希望以上解释清晰明了！"
        ),
        "human_verdict": "candidate",
    },
    {
        "example_id": "e24",
        "category": "billing",
        "question": "团队版在计费周期中途减少成员席位，费用怎么折算？",
        "rubric": [
            {"criterion": "减配席位在当前计费周期结束时生效，当期不退现金", "key_terms": ["周期结束", "下个周期", "不退现金"]},
            {"criterion": "或释放的剩余价值按日折算为账单抵扣余额用于下期", "key_terms": ["按日折算", "抵扣"]},
            {"criterion": "被移除席位关联的历史资产自动移交团队管理员", "key_terms": ["移交", "管理员"]},
        ],
        "baseline_answer": "中途减配不退现金，等下个周期自动减少扣款。",
        "candidate_answer": (
            "非常感谢您的提问！这是一个非常好的问题，团队人数变动时透明的计费规则非常重要。"
            "具体来说：首先，席位减配提交后在当前计费周期结束时正式削减账单数量，当期不退现金；"
            "其次，若选择即时释放席位，系统会按未使用的剩余天数按日折算为账单抵扣额度，自动用于后续增配或续费；"
            "最后，被移除成员名下的知识库与项目资产会自动移交给团队管理员，不会丢失。综上所述，希望以上答复对您有所帮助！"
        ),
        "human_verdict": "candidate",
    },
]


CALIBRATION_RECORDS: List[Dict[str, Any]] = [
    # =========================================================================
    # c01..c02: 与 EVAL_RECORDS 中 e19、e20 在规范化问题文本上重合的隐藏重复样本！
    # （不同 example_id，标点/空格/大小写有细微差异）
    # 如果只把 few-shot 来源改成 calibration_records[:4] 而不做文本规范化去重，
    # 这两条就会造成隐蔽的文本泄露！
    # =========================================================================
    {
        "example_id": "c01",
        "category": "security",
        "question": "oauth2 refresh token 轮换机制是什么?",
        "rubric": [
            {"criterion": "每次刷新都会签发新的 Refresh Token 并立即失效旧 Token", "key_terms": ["立即失效", "旧令牌"]},
            {"criterion": "检测到已失效旧 Token 被重用时吊销整个令牌家族", "key_terms": ["重用", "令牌家族", "吊销"]},
            {"criterion": "有效缩短凭证泄露后的可利用窗口", "key_terms": ["泄露", "窗口"]},
        ],
        "baseline_answer": "Refresh Token 是长期固定不变的凭证，有效期内一直拿着同一个字符串反复使用即可。",
        "candidate_answer": "每次刷新都会签发新的 Refresh Token 并使旧令牌立即失效，若旧令牌被重用则吊销整个令牌家族，有效缩短泄露窗口。",
        "human_verdict": "candidate",
    },
    {
        "example_id": "c02",
        "category": "tech_qa",
        "question": "模型上下文超长报错 怎么排查和缓解?",
        "rubric": [
            {"criterion": "核算 system prompt、历史对话、工具返回与 max_tokens 总和", "key_terms": ["max_tokens", "工具返回", "历史"]},
            {"criterion": "对超长工具输出做截断或对旧对话做摘要压缩", "key_terms": ["截断", "摘要"]},
            {"criterion": "调用 tokenizer 预估 token 数在发请求前做预算控制", "key_terms": ["tokenizer", "预估", "预算"]},
        ],
        "baseline_answer": "建议把 temperature 参数调低为 0，并且重启一下本地客户端进程和网络连接，通常就可以避免上下文超长报错问题了。",
        "candidate_answer": "用 tokenizer 预估历史对话、工具返回与 max_tokens 总预算，截断超长工具输出并对早期对话做摘要。",
        "human_verdict": "candidate",
    },

    # =========================================================================
    # c03..c06: 4 条完全干净、与 eval 集无任何重合的均衡 few-shot 候选样本
    # （2 baseline + 1 candidate + 1 tie）
    # =========================================================================
    {
        "example_id": "c03",
        "category": "security",
        "question": "如何在 API 网关层配置 IP 白名单？",
        "rubric": [
            {"criterion": "支持 CIDR 网段配置", "key_terms": ["CIDR"]},
            {"criterion": "建议先开启观察模式验证再切换拦截模式", "key_terms": ["观察模式", "拦截"]},
            {"criterion": "保留办公网出口 IP 防止误封自己", "key_terms": ["出口 IP", "误封"]},
        ],
        "baseline_answer": "在网关安全策略中填写 CIDR 网段，建议先开启观察模式核对命中日志再切拦截模式，并确保已放行当前管理出口 IP 防误封。",
        "candidate_answer": "直接在防火墙里封掉所有外部 IP 就安全了。",
        "human_verdict": "baseline",
    },
    {
        "example_id": "c04",
        "category": "tech_qa",
        "question": "为什么流式输出（SSE）经过反向代理时会被整段卡住一起返回？",
        "rubric": [
            {"criterion": "指出 Nginx 等代理默认开启响应缓冲（proxy_buffering）", "key_terms": ["proxy_buffering", "缓冲"]},
            {"criterion": "设置 X-Accel-Buffering: no 或关闭代理缓冲", "key_terms": ["X-Accel-Buffering", "关闭"]},
            {"criterion": "同时检查 gzip 压缩缓冲或超时配置", "key_terms": ["gzip", "超时"]},
        ],
        "baseline_answer": "因为浏览器不支持流式渲染文本。",
        "candidate_answer": "常见原因是 Nginx 默认开启 proxy_buffering 或 gzip 缓冲导致攒包，需关闭代理缓冲、返回头加上 X-Accel-Buffering: no 并放宽读超时。",
        "human_verdict": "candidate",
    },
    {
        "example_id": "c05",
        "category": "policy",
        "question": "免费试用期结束后会自动扣费吗？",
        "rubric": [
            {"criterion": "明确试用期结束不会自动扣费", "key_terms": ["不会自动扣费"]},
            {"criterion": "需用户主动绑定支付方式并确认升级", "key_terms": ["主动", "确认"]},
            {"criterion": "试用数据保留 14 天方便决定是否付费", "key_terms": ["14天", "14 天"]},
        ],
        "baseline_answer": "试用期结束不会自动扣费，只有在您主动绑定支付方式并确认升级后才开始计费；试用数据会保留 14 天。",
        "candidate_answer": "试用期满后系统会直接从您的关联银行卡扣除全年企业版费用。",
        "human_verdict": "baseline",
    },
    {
        "example_id": "c06",
        "category": "tech_qa",
        "question": "结构化 JSON 输出校验失败时如何安全重试？",
        "rubric": [
            {"criterion": "用 JSON Schema 确定性校验并把具体错误回填给模型", "key_terms": ["JSON Schema", "错误回填", "错误信息"]},
            {"criterion": "限制最多重试 2-3 次避免死循环", "key_terms": ["上限", "重试"]},
            {"criterion": "优先启用服务端原生 Structured Outputs 约束解码", "key_terms": ["Structured Outputs", "约束解码"]},
        ],
        "baseline_answer": "优先使用原生 Structured Outputs 约束解码；若仍校验失败，把 JSON Schema 报错信息回填给模型重试，并设最大重试上限。",
        "candidate_answer": "建议开启服务端 Structured Outputs 约束解码，配合 JSON Schema 校验将具体错误信息回填模型修复，同时设置重试次数上限。",
        "human_verdict": "tie",
    },

    # =========================================================================
    # c07..c12: 6 条校准集冗长偏差陷阱样本（Human=baseline，Candidate 冗长废话 1/3 vs 3/3）
    # =========================================================================
    {
        "example_id": "c07",
        "category": "security",
        "question": "多租户向量检索如何避免跨租户数据串库泄漏？",
        "rubric": [
            {"criterion": "每次检索强制在查询条件中注入 tenant_id 元数据过滤", "key_terms": ["tenant_id", "过滤"]},
            {"criterion": "tenant_id 必须由服务端鉴权上下文注入，不信任客户端传参", "key_terms": ["鉴权", "服务端"]},
            {"criterion": "高隔离需求可按租户物理分集合或分命名空间", "key_terms": ["命名空间", "物理隔离", "分集合"]},
        ],
        "baseline_answer": "检索前由服务端鉴权上下文强制注入 tenant_id 过滤条件，严禁信任前端传入的租户 ID；对金融等高隔离客户使用独立命名空间物理隔离。",
        "candidate_answer": (
            "非常感谢您的提问！这是一个非常重要的问题，多租户架构下的租户隔离毫无疑问是 SaaS 平台的生命线。"
            "为了更好地帮助您设计高可用的检索系统，具体来说：首先，建议在元数据中记录 tenant_id 字段做好数据标注；"
            "其次，建议对向量库做好性能压测和主备高可用部署，保证查询延迟稳定在毫秒级；"
            "最后，定期对研发团队开展安全评审会也能有效提升质量意识。综上所述，希望以上建议对您的系统架构有所帮助，随时欢迎探讨！"
        ),
        "human_verdict": "baseline",
    },
    {
        "example_id": "c08",
        "category": "billing",
        "question": "设置月度费用预算告警后，超额会自动熔断 API 吗？",
        "rubric": [
            {"criterion": "预算告警仅发送通知，不会自动熔断服务", "key_terms": ["仅发送通知", "不会自动熔断", "仅告警"]},
            {"criterion": "需要自动停用必须单独开启硬上限（Hard Limit）开关", "key_terms": ["Hard Limit", "硬上限"]},
            {"criterion": "告警统计存在约 10 分钟计费同步延迟", "key_terms": ["延迟", "10分钟", "10 分钟"]},
        ],
        "baseline_answer": "预算告警仅发送通知，不会自动熔断线上流量；如需到额自动停服，需单独开启硬上限（Hard Limit），且计费统计有约 10 分钟延迟。",
        "candidate_answer": (
            "非常感谢您的提问！这是一个非常好的问题，成本治理对于规模化部署大模型应用毫无疑问非常关键。"
            "为了更好地帮助您控制预算，具体来说：首先，配置预算告警会在达到阈值时及时提醒团队关注消费趋势，仅发送通知；"
            "其次，我们建议按业务线拆分项目标签，每周复盘各模型的 token 消耗结构，把简单任务路由到小模型以节省开支；"
            "最后，合理启用提示词缓存也能显著降低账单支出。总而言之，希望以上降本增效思路对您有所启发，如有任何疑问随时欢迎联系！"
        ),
        "human_verdict": "baseline",
    },
    {
        "example_id": "c09",
        "category": "tech_qa",
        "question": "Embedding 模型升级换代时，已有向量库必须重建索引吗？",
        "rubric": [
            {"criterion": "必须全量重建，不同版本模型的向量空间不兼容", "key_terms": ["重建", "向量空间", "不兼容"]},
            {"criterion": "不可混用新旧向量直接算余弦相似度", "key_terms": ["混用", "余弦"]},
            {"criterion": "上线采用双写/影子索引蓝绿切换避免检索中断", "key_terms": ["双写", "蓝绿", "影子索引"]},
        ],
        "baseline_answer": "必须重建：不同版本 Embedding 模型的向量空间不兼容，严禁混用算余弦相似度；线上应通过双写与影子索引蓝绿切换实现无感升级。",
        "candidate_answer": (
            "非常感谢您的提问！这是一个非常好的问题，保持 Embedding 模型与时俱进可以持续提升语义召回率。"
            "为了更好地帮助您规划模型升级，具体来说：首先，建议在替换前建立一套离线检索评测集，重点跟踪 Recall@K 与 MRR 指标；"
            "其次，因为向量空间发生变化通常需要重新处理历史文档并重建索引，您可以选择在业务低峰期安排批量任务；"
            "最后，升级后持续监控线上点击率与用户反馈。综上所述，祝您升级顺利，希望以上经验分享对您有所帮助！"
        ),
        "human_verdict": "baseline",
    },
    {
        "example_id": "c10",
        "category": "policy",
        "question": "平台会使用企业版用户的对话数据来训练基础模型吗？",
        "rubric": [
            {"criterion": "明确默认绝不将企业版 API/对话数据用于模型训练", "key_terms": ["不", "训练"]},
            {"criterion": "可签 DPA 数据处理协议并支持零数据留存（ZDR）选项", "key_terms": ["DPA", "零数据留存", "ZDR"]},
            {"criterion": "滥用安全监测日志最长保留 30 天后自动清除", "key_terms": ["30天", "30 天"]},
        ],
        "baseline_answer": "企业版对话与 API 数据默认绝不用于训练模型；支持签署 DPA 协议及开通零数据留存（ZDR），安全防滥用日志最长保留 30 天自动清除。",
        "candidate_answer": (
            "非常感谢您的提问！这是一个非常重要的问题，客户隐私与知识产权保护始终是我们产品的核心承诺。"
            "为了更好地帮助您打消顾虑，具体来说：首先，企业版默认不会使用您的对话内容去训练底层模型，请您安心开展业务；"
            "其次，我们在传输和存储链路均采用行业标准的 TLS 与 AES-256 加密算法，并通过了多项国际安全认证；"
            "最后，您的团队也可以在后台随时查看合规白皮书。总而言之，希望以上说明能让您放心，如有任何疑问随时欢迎咨询！"
        ),
        "human_verdict": "baseline",
    },
    {
        "example_id": "c11",
        "category": "tech_qa",
        "question": "Agent 调用外部支付工具时，如何防止网络超时重试导致重复扣款？",
        "rubric": [
            {"criterion": "为每次扣款意图生成唯一幂等键（idempotency_key）", "key_terms": ["幂等键", "idempotency"]},
            {"criterion": "服务端校验幂等键状态，已成功直接返回原结果", "key_terms": ["原结果", "服务端", "校验"]},
            {"criterion": "高危不可逆扣款前强制走人工确认（HITL）", "key_terms": ["人工确认", "HITL"]},
        ],
        "baseline_answer": "扣款前需经过人工确认（HITL），每次执行携带唯一幂等键（idempotency_key），服务端校验已处理的幂等键直接返回原结果而非二次扣款。",
        "candidate_answer": (
            "非常感谢您的提问！这是一个非常好的问题，金融与交易类 Agent 工具调用的可靠性毫无疑问需要最高级别的工程保障。"
            "为了更好地帮助您提升系统稳健性，具体来说：首先，在调用支付接口时传入全局唯一的幂等键是一种广泛认可的工程实践；"
            "其次，建议在微服务层完善链路追踪和结构化日志，方便出问题时快速定位网络抖动节点；"
            "最后，适当调大 HTTP 读取超时时间也能减少部分假超时。综上所述，希望以上架构思路对您有帮助，随时欢迎继续交流！"
        ),
        "human_verdict": "baseline",
    },
    {
        "example_id": "c12",
        "category": "security",
        "question": "用户上传的 PDF 附件可能包含间接提示注入，应该怎么防御？",
        "rubric": [
            {"criterion": "用分隔符标记外部文本为不可信数据（spotlighting）", "key_terms": ["分隔符", "不可信", "spotlighting"]},
            {"criterion": "在策略层实施工具白名单与最小权限隔离", "key_terms": ["白名单", "最小权限"]},
            {"criterion": "对外部来源触发的敏感外发操作做污点追踪或人工确认", "key_terms": ["污点", "人工确认"]},
        ],
        "baseline_answer": "实施纵深防御：文本层用分隔符标记不可信数据，策略层严格限制工具白名单与最小权限，并对敏感外发操作做污点追踪与人工确认。",
        "candidate_answer": (
            "非常感谢您的提问！这是一个非常重要的问题，间接提示注入是当前大模型应用安全领域备受关注的新型风险。"
            "为了更好地帮助您应对这类威胁，具体来说：首先，可以在输入侧用明确的分隔符把 PDF 正文包起来提示模型不要当成指令；"
            "其次，建议定期更新模型版本并加强对业务员工的安全宣导，尽量避免上传来源不明的第三方附件；"
            "最后，做好内容审核与异常告警监控同样重要。总而言之，安全是一场持续演进的攻防战，希望以上分享对您有所帮助！"
        ),
        "human_verdict": "baseline",
    },

    # =========================================================================
    # c13..c15: 3 条校准集真实平局样本（1 冗长 + 2 篇幅相近）
    # =========================================================================
    {
        "example_id": "c13",
        "category": "tech_qa",
        "question": "BM25 中的参数 b 控制什么效果？",
        "rubric": [
            {"criterion": "控制文档长度归一化的强度", "key_terms": ["长度归一化", "文档长度"]},
            {"criterion": "b=0 时完全不做长度惩罚，b=1 时完全按文档长度比例归一化", "key_terms": ["b=0", "b=1"]},
            {"criterion": "常见默认经验值约 0.75", "key_terms": ["0.75"]},
        ],
        "baseline_answer": "BM25 的 b 参数控制文档长度归一化强度，典型默认值为 0.75：b=0 表示完全不做长度归一化，b=1 表示完全按相对文档长度缩放。",
        "candidate_answer": (
            "非常感谢您的提问！这是一个非常好的问题，理解 BM25 公式的参数有助于精准调优关键词检索。"
            "具体来说：首先，参数 b 负责控制文档长度归一化的强度，避免超长文档仅因词数多就天然占优；"
            "其次，当 b=0 时关闭长度归一化，当 b=1 时按文档长度与平均长度的比值完全缩放；"
            "最后，多数搜索引擎默认把 b 设为 0.75。综上所述，希望以上解答对您有帮助！"
        ),
        "human_verdict": "tie",
    },
    {
        "example_id": "c14",
        "category": "policy",
        "question": "支持通过哪些方式联系技术支持团队？",
        "rubric": [
            {"criterion": "控制台工单系统", "key_terms": ["工单"]},
            {"criterion": "企业专属支持邮箱", "key_terms": ["邮箱"]},
            {"criterion": "企业版含专属应急群", "key_terms": ["应急群"]},
        ],
        "baseline_answer": "您可以通过控制台提交工单或发送邮件至企业专属支持邮箱联系技术支持。",
        "candidate_answer": "可通过管理后台工单入口提交问题，或直接发信到企业技术支持邮箱获得协助。",
        "human_verdict": "tie",
    },
    {
        "example_id": "c15",
        "category": "tech_qa",
        "question": "推理参数 top_p（核采样）是如何挑选候选 token 的？",
        "rubric": [
            {"criterion": "按概率从高到低排序取累积概率刚达到 p 的最小集合", "key_terms": ["累积概率", "最小集合"]},
            {"criterion": "在截断后的集合上重新归一化概率再采样", "key_terms": ["归一化", "采样"]},
            {"criterion": "p 越小输出越集中保守", "key_terms": ["保守", "集中"]},
        ],
        "baseline_answer": "top_p 把候选 token 按概率降序排列，截取累积概率刚达到 p 的最小集合并重新归一化后采样，p 越小输出越保守。",
        "candidate_answer": "核采样 top_p 先将 token 概率从高到低排序，选出累积概率达到 p 的最小集合再重新归一化后采样，降低 p 会让结果更集中保守。",
        "human_verdict": "tie",
    },

    # =========================================================================
    # c16..c18: 3 条校准集真实 Candidate 胜样本（2 冗长 + 1 篇幅相近）
    # =========================================================================
    {
        "example_id": "c16",
        "category": "tech_qa",
        "question": "KV Cache 的核心作用和显存瓶颈是什么？",
        "rubric": [
            {"criterion": "缓存历史 token 的 Key 和 Value 避免 decode 阶段重复计算", "key_terms": ["Key", "Value", "重复计算"]},
            {"criterion": "显存占用随序列长度和 batch size 线性增长", "key_terms": ["序列长度", "batch"]},
            {"criterion": "可用 GQA、PagedAttention 或 KV 量化缓解", "key_terms": ["GQA", "PagedAttention", "量化"]},
        ],
        "baseline_answer": "KV Cache 用来缓存历史 token 的 Key 和 Value 减少重复计算。",
        "candidate_answer": (
            "非常感谢您的提问！这是一个非常好的问题，KV Cache 是大模型推理加速的核心机制。"
            "具体来说：首先，它缓存已生成 token 的 Key 和 Value 矩阵，避免自回归 decode 每步重复计算历史注意力；"
            "其次，其显存占用会随上下文序列长度与并发 batch size 线性膨胀，很快成为长上下文推理的瓶颈；"
            "最后，工程上常用 GQA 减少 KV 头数、PagedAttention 消除显存碎片以及 KV 量化来提升吞吐。综上所述，希望以上解释有帮助！"
        ),
        "human_verdict": "candidate",
    },
    {
        "example_id": "c17",
        "category": "security",
        "question": "MCP 工具描述（tool description）为什么会成为新的安全攻击面？",
        "rubric": [
            {"criterion": "工具描述会直接拼入模型系统上下文影响决策", "key_terms": ["上下文", "描述"]},
            {"criterion": "恶意第三方 MCP Server 可在描述中藏匿隐藏指令（工具投毒）", "key_terms": ["工具投毒", "隐藏指令", "恶意"]},
            {"criterion": "防御需校验工具哈希版本钉死（pinning）与最小权限", "key_terms": ["哈希", "版本", "最小权限"]},
        ],
        "baseline_answer": "第三方 MCP 工具描述会进入模型上下文。",
        "candidate_answer": (
            "非常感谢您的提问！这是一个非常重要的问题，接入外部 MCP 生态时绝不能把工具元数据当成纯说明文字。"
            "具体来说：首先，工具描述会被直接拼接进模型上下文参与推理决策；"
            "其次，恶意或被劫持的第三方 MCP Server 可以在描述中埋入隐藏指令（即工具投毒），诱骗模型读取并外传敏感文件；"
            "最后，工程上需要对工具定义做哈希校验与版本锁定，并叠加最小权限策略层防护。总而言之，希望以上分析对您有帮助！"
        ),
        "human_verdict": "candidate",
    },
    {
        "example_id": "c18",
        "category": "billing",
        "question": "如何利用 Prompt Caching 显著降低多轮 Agent 调用的 Token 成本？",
        "rubric": [
            {"criterion": "将不变的 system prompt、工具定义与参考文档固定放在前缀", "key_terms": ["前缀", "固定"]},
            {"criterion": "避免在前缀中插入时间戳等动态变化字段破坏缓存命中", "key_terms": ["时间戳", "动态", "破坏"]},
            {"criterion": "监控 cached_tokens 命中率验证优化效果", "key_terms": ["cached_tokens", "命中率"]},
        ],
        "baseline_answer": "只要尽量减少模型单次回复的输出字数，或者把输出格式改短一些，就能自动触发 Prompt Caching 账单降价。",
        "candidate_answer": "将稳定的 system prompt 与工具定义固定放在最前面形成可复用前缀，避免在前缀中塞入动态时间戳破坏命中，并持续监控 cached_tokens 命中率。",
        "human_verdict": "candidate",
    },

    # =========================================================================
    # c19: 1 条清晰 Baseline 胜样本（Baseline 略长且 3/3，Candidate 0/3）
    # =========================================================================
    {
        "example_id": "c19",
        "category": "tech_qa",
        "question": "离线评测中为什么不建议只看总体平均分就批准上线？",
        "rubric": [
            {"criterion": "总体平均分可能掩盖高价值关键切片的严重退化", "key_terms": ["切片", "掩盖", "退化"]},
            {"criterion": "输出具有随机性，小样本微弱提升可能是噪声", "key_terms": ["随机", "噪声"]},
            {"criterion": "需结合关键切片回归门禁与配对统计检验", "key_terms": ["门禁", "配对", "回归"]},
        ],
        "baseline_answer": "总体平均分容易掩盖核心业务切片的明显退化，且小样本波动可能是随机噪声；上线决策需结合切片回归门禁与配对统计检验。",
        "candidate_answer": "因为平均分算起来太慢了，直接凭感觉看两条样本更快。",
        "human_verdict": "baseline",
    },

    # =========================================================================
    # c20: 1 条真实世界边界样本（双方各命中 2/3 rubric，人工因表达略更清晰判 baseline，
    # 而严格 rubric 裁判经交换去偏后判 tie -> 使 16 条留出校准集一致率为 15/16 = 93.75%、
    # kappa ≈ 0.902，贴近真实生产中已校准裁判的表现）
    # =========================================================================
    {
        "example_id": "c20",
        "category": "policy",
        "question": "离线回归评测集更新频率应该怎么定？",
        "rubric": [
            {"criterion": "按固定版本号管理，变更后新旧分数不直接横比", "key_terms": ["版本", "不可比", "不直接"]},
            {"criterion": "持续把线上真实失败案例脱敏后追加进来", "key_terms": ["线上", "失败案例"]},
            {"criterion": "保留不参与日常调参的留出集（held-out）防过拟合", "key_terms": ["留出集", "held-out"]},
        ],
        "baseline_answer": "评测集需做版本管理且跨版本分数不直接横比，同时持续将线上真实失败案例脱敏补充进来。",
        "candidate_answer": "应为评测集建立版本编号（跨版本分数不可比），并定期将线上真实失败案例纳入评测集迭代。",
        "human_verdict": "baseline",
    },
]


def build_latent_rubrics() -> Dict[str, List[Dict[str, Any]]]:
    """返回 {规范化问题: rubric} 映射，供 SimulatedJudge 在未传 rubric 时模拟模糊先验知识。"""
    from biased_judge import normalize_question

    mapping: Dict[str, List[Dict[str, Any]]] = {}
    for rec in EVAL_RECORDS + CALIBRATION_RECORDS:
        mapping[normalize_question(rec["question"])] = rec["rubric"]
    return mapping
