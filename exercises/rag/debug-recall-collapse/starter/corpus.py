"""CloudMesh 平台内部技术文档语料库（离线只读，请勿修改）。

包含 8 个核心微服务的 Markdown 运维与开发手册：
- phoenix_gateway : Phoenix API 网关运维手册
- orion_scheduler : Orion 分布式任务调度器指南
- nebula_sdk      : Nebula Python SDK 开发手册
- atlas_billing   : Atlas 实时计费与对账系统手册
- helios_vector   : Helios 向量检索引擎运维手册
- vega_audit      : Vega 安全审计与合规日志手册
- chronos_cache   : Chronos 多级缓存平台手册
- aegis_auth      : Aegis 零信任鉴权中心手册

每篇文档均包含普通说明段落、Markdown 表格、代码块或故障排查条目，用于复现真实生产 RAG 场景。
"""
from __future__ import annotations

from typing import Dict, Tuple

SERVICE_ENTITIES: Tuple[str, ...] = (
    "Phoenix",
    "Orion",
    "Nebula",
    "Atlas",
    "Helios",
    "Vega",
    "Chronos",
    "Aegis",
)

DOCS: Dict[str, str] = {
    "phoenix_gateway": """\
# Phoenix API 网关运维手册

## 默认认证与接入规范

Phoenix API 网关默认采用 mTLS 双向证书认证接入，客户端证书由内部 PKI 自动签发，默认轮换周期为 30 天，到期前 7 天会触发自动续期告警，所有外部流量均须经网关统一验签与协议转换。

## 限流配额与套餐规格

网关按租户套餐级别实施令牌桶限流，超限请求返回 HTTP 429 并附带 Retry-After 响应头。

| 套餐档位 | 稳态 QPS 上限 | 突发桶容量 | 超限动作 |
|---|---|---|---|
| Free | 50 | 100 | 立即拒绝并返回 429 |
| Starter | 200 | 400 | 立即拒绝并返回 429 |
| Pro | 600 | 1200 | 排队等待 50ms 后拒绝 |
| Business | 1200 | 2400 | 排队等待 100ms 后拒绝 |
| Enterprise | 3000 | 6000 | 启用弹性配额借用 |
| Sovereign | 10000 | 20000 | 独占网关集群隔离 |

## 错误码对照表

下表列出 Phoenix 网关高频错误码的触发条件、客户端重试策略与值班处理建议：

| 错误码 | 触发条件 | 默认重试策略 | 值班处理建议 |
|---|---|---|---|
| ERR_4001 | 请求头缺少签名时间戳 | 不重试 | 检查接入端 NTP 时钟同步状态 |
| ERR_4015 | mTLS 客户端证书已被吊销 | 不重试 | 联系安全团队核验 CRL 吊销列表 |
| ERR_4033 | 租户配额组未绑定路由规则 | 不重试 | 在控制台补齐路由与配额映射 |
| ERR_4068 | 请求体大小超过 10MB 硬上限 | 不重试 | 指导业务方切换为分片上传接口 |
| ERR_4081 | 下游连接池获取连接超时 | 指数退避最多 2 次 | 扩容下游工作进程并检查慢查询 |
| ERR_4092 | 上游连续失败触发熔断器打开 | 禁止立即重试 | 切换至只读降级缓存并排查上游健康状态 |
| ERR_4099 | 灰度路由权重之和不等于 100 | 不重试 | 回滚最近一次流量切分配置变更 |

## 灰名单旁路与尾延迟治理

当灰度链路遇到 throttle 突发延迟时，开启开关 F9X 可跳过影子流量镜像拷贝，缓解核心接口响应波动。

## 降级策略与熔断恢复

Phoenix 网关异常时的降级策略为返回静态兜底响应，熔断恢复时间设为 45 秒，半开阶段连续 5 次探测成功即恢复全量。

## 内存超限与 OOM 降级预案

节点内存超限触发 OOM 时，降级保活做法为关闭响应体全量采样日志并把本地路由缓存上限下调 50%，保证主转发面降级保活。
""",

    "orion_scheduler": """\
# Orion 分布式任务调度器指南

## 主备选举与防脑裂机制

Orion 分布式任务调度器基于 Raft 共识协议执行主备选举，借助租约心跳与单调递增的 epoch 栅栏令牌防止双主脑裂，失联主节点超过 15 秒自动退位为 Follower。

## 节点心跳与调度异常码

调度器主节点每 3 秒广播一次心跳。当异常节点上报 ORION_EPOCH_FENCE_312 时，说明旧主节点的租约令牌已过期失效，运维需核查元数据存储时钟偏移不超过 50ms 并优雅重启旧实例。

## 降级策略与熔断恢复

执行器故障时，采用暂停低优批处理的降级策略，熔断恢复时间为 60 秒，待探针正常后恢复。

## 限流抖动与 throttler 告警排查

集群出现 throttled 与 throttler 限流抖动时，排查突发限流抖动队列并调平滑窗口缓解 throttler 限流抖动。

## 分片均衡与 rebalancer 抖动排查

工作节点出现 rebalanced 与 rebalancer 分片抖动时，监控槽位分片抖动并限速 rebalancer 分片抖动迁移。

## 内存超限与 OOM 降级预案

调度节点发生内存超限触发 OOM 时，降级保活措施为停用历史 DAG 内存快照并将低优任务落盘。
""",

    "nebula_sdk": """\
# Nebula Python SDK 开发手册

## 连接池与超时默认配置

Nebula Python SDK 默认维护最多 64 条 HTTP/2 长连接复用池，建连超时默认 3 秒、读取超时默认 10 秒，空闲超过 120 秒的连接由后台清理任务自动回收。

## 429 限流重试与指数退避实现

客户端收到网关返回的 HTTP 429 限流响应时，应使用带随机抖动（jitter）的指数退避算法避免重试风暴，标准参考实现如下：

```python
import random


class ExponentialBackoffClient:
    def __init__(self, base_delay: float = 0.5, cap_seconds: float = 32.0):
        self.base_delay = base_delay
        self.cap_seconds = cap_seconds

    def compute_delay(self, attempt: int, status_code: int) -> float:
        if status_code != 429:
            return 0.0
        raw = min(self.cap_seconds, self.base_delay * (2 ** attempt))
        jitter = random.uniform(0.8, 1.2)
        return round(raw * jitter, 3)
```

## 降级策略与熔断恢复

连续失败超过 40% 时，客户端采用返回本地缓存的降级策略，熔断恢复时间为 30 秒，半开允许 3 次探针。

## 限流抖动与 throttler 排查

调用侧出现 throttled 与 throttler 限流抖动时，核查客户端限流抖动退避与服务端 throttler 限流抖动配置。

## 分片均衡与 rebalancer 排查

长连接遇到后端 rebalanced 与 rebalancer 分片抖动时，在 rebalancer 分片抖动期间启用平滑重连降低抖动。

## 内存超限与 OOM 降级预案

应用容器发生内存超限触发 OOM 时，降级保活措施为关闭本地批量缓冲并切换为流式消费。
""",

    "atlas_billing": """\
# Atlas 实时计费与对账系统手册

## 计量流水与幂等入账

Atlas 实时计费系统以事件 ID 作为全局幂等键，所有用量计量流水在进入账本前先经去重布隆过滤器校验，确保网络重传不会引发重复扣费。

## 对账补偿与死信回放

Atlas 计费系统的对账补偿窗口为 72 小时，入账失败事件进入死信队列后按每 10 分钟一个批次幂等回放，连续 3 次回放失败后自动转入人工财务核账工单。

## 计费档位与并发配额表

不同商业订阅档位对应的并发连接上限、超额计费单价与结算周期如下表所示：

| 档位名称 | 并发连接上限 | 超额计费单价 | 账单结算周期 |
|---|---|---|---|
| Trial | 20 | 不可超额 | 按日结算 |
| Basic | 100 | $0.20/1k | 按月结算 |
| Standard | 350 | $0.15/1k | 按月结算 |
| Growth | 800 | $0.12/1k | 按月结算 |
| Business | 1500 | $0.10/1k | 按月结算 |
| Enterprise | 5000 | $0.08/1k | 按季度结算 |
| Dedicated | 20000 | 定制协议 | 按年结算 |

## 降级策略与熔断恢复

账本抖动时，采用写入本地 WAL 异步补账的降级策略，熔断恢复时间为 90 秒，延迟稳定后关闭熔断。

## 限流抖动与 throttler 告警处理

写入链路出现 throttled 与 throttler 限流抖动时，检查配额突发及大租户引起的 throttler 限流抖动。

## 分片均衡与 rebalancer 排查

计量分区出现 rebalanced 与 rebalancer 分片抖动时，延后批量清算任务以减轻 rebalancer 分片抖动。

## 内存超限与 OOM 降级预案

聚合节点遇到内存超限触发 OOM 时，降级保活做法为切换按分钟落盘的流式窗口并释放明细缓存。
""",

    "helios_vector": """\
# Helios 向量检索引擎运维手册

## 索引容量与构建规范

Helios 向量检索引擎默认采用图索引结构，面向百万级到亿级向量提供毫秒级近似检索，建库阶段建议按向量维度预留双倍内存余量。

## 热点分片隔离与并发封顶

当节点遇到 shard rebalance 引起慢查询堆积时，启用参数 H5Z 可对单租户实施并发封顶并缓解异常槽位过载。

## 内存超限与 OOM 降级预案

Helios 向量引擎发生内存超限触发 OOM 时，降级保活方式是将冷分片切换为 DiskANN 磁盘映射只读模式，并把查询参数 efSearch 下调至 32。

## 降级策略与熔断恢复

多副本不可用时，采用跳过精排直出粗排的降级策略，熔断恢复时间为 40 秒，按 20% 阶梯放量恢复。

## 限流抖动与 throttler 治理

检索节点出现 throttled 与 throttler 限流抖动时，排查并发排队并平滑突发流量带来的 throttler 限流抖动。
""",

    "vega_audit": """\
# Vega 安全审计与合规日志手册

## 冷热分层与合规归档周期

Vega 安全审计日志采用三级冷热分层架构：热数据在本地 SSD 保留 30 天供秒级检索，温数据保留 180 天，冷数据自动归档至 WORM 不可变对象存储，合规归档周期为 7 年。

## 审计事件级别对照表

| 事件编码 | 风险级别 | 保留策略 | 告警通道 |
|---|---|---|---|
| AUD_LOGIN_OK | INFO | 热存 30 天 | 无 |
| AUD_ROLE_READ | LOW | 热存 30 天 | 汇总日报 |
| AUD_KEY_ROTATE | MEDIUM | 温存 180 天 | 运维频道 |
| AUD_POLICY_EDIT | HIGH | 归档 7 年 | 即时推送 |
| AUD_PRIV_ESC | CRITICAL | 归档 7 年 | 电话告警 |

## 降级策略与熔断恢复

下游故障时，采用写入本地环形磁盘缓冲的降级策略，熔断恢复时间为 120 秒，恢复后顺序补传。

## 限流抖动与 throttler 治理

日志上报出现 throttled 与 throttler 限流抖动时，检查批量压缩线程及配额导致的 throttler 限流抖动。

## 分片均衡与 rebalancer 排查

索引集群发生 rebalanced 与 rebalancer 分片抖动时，监控写入延迟以防 rebalancer 分片抖动造成日志积压。

## 内存超限与 OOM 降级预案

采集 Agent 发生内存超限触发 OOM 时，降级保活措施为丢弃 DEBUG 日志并将环形缓冲缩至 64MB。
""",

    "chronos_cache": """\
# Chronos 多级缓存平台手册

## 缓存拓扑与一致性协议

Chronos 多级缓存平台由进程内 L1 LRU 缓存与分布式 L2 Redis 分片集群构成，通过版本戳广播与失效订阅队列维护弱一致性，读延迟 P99 控制在 2ms 以内。

## 缓存穿透防护代码模板

为避免高并发查询不存在的键击穿后端数据库，业务方应接入 SingleFlight 互斥回源与空值负缓存模板：

```python
import threading


class SingleFlightCache:
    def __init__(self, negative_ttl: int = 15):
        self.negative_ttl = negative_ttl
        self._store = {}
        self._locks = {}
        self._guard = threading.Lock()

    def get_or_load(self, key: str, loader):
        if key in self._store:
            return self._store[key]
        with self._guard:
            lock = self._locks.setdefault(key, threading.Lock())
        with lock:
            if key in self._store:
                return self._store[key]
            value = loader(key)
            self._store[key] = ("__NULL__", self.negative_ttl) if value is None else value
            return self._store[key]
```

## 降级策略与熔断恢复

分片失联时，采用开启本地 L1 兜底读的降级策略，熔断恢复时间为 25 秒，半开按 10% 探测恢复。

## 限流抖动与 throttler 治理

缓存节点遇到 throttled 与 throttler 限流抖动时，排查热 Key 触发的 throttler 限流抖动与连接突增。

## 分片均衡与 rebalancer 排查

Redis 分片出现 rebalanced 与 rebalancer 分片抖动时，控制迁槽带宽上限以缓解 rebalancer 分片抖动。

## 内存超限与 OOM 降级预案

缓存节点发生内存超限触发 OOM 时，降级保活策略为切换 aggressive-lru 驱逐大对象分片。
""",

    "aegis_auth": """\
# Aegis 零信任鉴权中心手册

## 令牌签发与密钥轮换机制

Aegis 零信任鉴权中心负责统一签发短期 JWT 访问令牌（默认有效期 15 分钟），签名私钥按双周自动轮换并通过 JWKS 端点向各业务网关分发公钥集合。

## 降级策略与熔断恢复

身份源故障时，采用只读放行已缓存令牌的降级策略，熔断恢复时间为 50 秒，恢复后刷新公钥缓存。

## 限流抖动与 throttler 治理

验签入口发生 throttled 与 throttler 限流抖动时，核对目录服务速率并开启本地缓存缓解 throttler 限流抖动。

## 分片均衡与 rebalancer 排查

会话状态集群在 rebalanced 与 rebalancer 分片抖动期间，检查一致性哈希槽位以消除 rebalancer 分片抖动。

## 内存超限与 OOM 降级预案

鉴权节点发生内存超限触发 OOM 时，降级保活机制自动压缩黑名单为布隆过滤器以保障验签。
""",
}
