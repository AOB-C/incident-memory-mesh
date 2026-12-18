# Incident Memory Mesh — ContextCon Hackathon

三个 agent（分诊 triage / 诊断 diagnosis / 修复 repair）共享一个
Meko datapack 处理故障工单：第一次故障全程排查，
把结论写进共享记忆；第二次同类故障由**全新 agent 实例**先检索共享记忆，
直接命中已有解法。演示前后对比：解决步数 / token 估算 / 耗时。

- 赛事：ContextCon hackathon（Yugabyte Meko），截止 2027-01-18 15:59（北京），奖金 $10,000 / 5 名
- 方案 A：Incident Memory Mesh
- 当前状态：**已接真实 Meko datapack 并完成一轮完整重测**（2026-12-18，
  run_id=5c6fef75）。`MekoMCPStore` 把五类接口逐方法映射到 Meko MCP tools，
  agent 代码不改；本地内存版保留作离线 demo/单测。HackerEarth 已报名（Solo）。

## 架构

```
合成工单 (tickets.py)
      │
      ▼
┌───────────┐   ┌────────────┐   ┌───────────┐
│  triage   │──▶│ diagnosis  │──▶│  repair   │
│ 分类+查记忆│   │ 排查/验证   │   │ 修复/复用  │
└─────┬─────┘   └─────┬──────┘   └─────┬─────┘
      └───────────────┼────────────────┘
                      ▼
        SharedMemoryStore（抽象接口）
        ├─ conversations   每工单的 agent 对话线程
        ├─ memory          情景记录：见过什么故障、根因是什么
        ├─ knowledge       蒸馏的 runbook 条目
        ├─ decision traces 诊断/修复决策链（可审计）
        └─ artifacts       修复方案等具体产物
                      │
        ┌─────────────┴──────────────┐
        ▼                            ▼
 InMemorySharedMemoryStore     MekoMCPStore（真实接入）
 （离线 demo / 单测）           （Meko MCP endpoint + datapack）
```

流程（`orchestrator.run_incident`，每个工单新建 agent 实例、无本地状态）：

1. **triage**：分类，先检索 memory + knowledge（按 fault_type tag 过滤防误命中）。
2. **diagnosis**：未命中 → 全程排查（5–6 步）；命中 → 取回已记根因并验证症状吻合（2 步）。
3. **repair**：未命中 → 设计/应用/验证修复，并写入 memory + knowledge +
   artifact（4 步）；命中 → 直接复用已存修复 artifact（1 步）。
   每步都写 conversation 消息与 decision trace。

合成工单（`tickets.generate_incidents`，确定性、无随机）：2 类故障各 2 次，
交错顺序 `[A1, B1, A2, B2]`，第二次是不同服务实例、同根因：

- `db_connection_pool_exhausted`：连接池耗尽（checkout-api → orders-api）
- `disk_full_log_rotation`：日志轮转失效撑满磁盘（ingest-worker-1 → -2）

## 运行

纯 Python 标准库（≥3.10），无第三方依赖、无需联网。

```bash
cd ~/workspace/contextcon
PYTHONPATH=src python3 scripts/run_demo.py      # 本地模拟前后对比 demo
PYTHONPATH=src python3 -m unittest discover -s tests -v   # 测试（离线）
# 真实 Meko demo（凭据从 env 或 ~/.agent-headed-browser/meko_*.txt 0600 文件读，
# 不打印、不入库；MEKO_PROXY 为可选 SOCKS5 出口）：
MEKO_PROXY=socks5h://127.0.0.1:1080 PYTHONPATH=src python3 scripts/run_demo_meko.py
```

## 指标说明

demo 输出指标表：每工单的 memory 是否命中、总步数、token 估算、实测耗时，
并按故障类配对给出 1st → 2nd 的降幅。

- **步数**：agent 动作计数（triage 恒 2；diagnosis 全排查 5–6 / 命中验证 2；
  repair 新修复 4 / 复用 artifact 1）。
- **token 估算**：`estimate_tokens` 按 ~4 字符/token 估算 agent 输出文本，
  是对比用的估算值、非计费数；接真实 LLM 后换成 provider usage。
- **耗时**：`time.perf_counter` 实测。本地模拟无网络延迟、绝对值仅供参考；
  真实版耗时含 MCP 网络往返与 KB 索引轮询（首次写入更慢，见下表）。

## 真实 Meko 重测结果（2026-12-18，datapack incident-memory-mesh）

一轮完整 demo（2 类故障各 2 次，交错 A1/B1/A2/B2），全新 agent 实例、
记录按 run_id 作用域隔离（重跑仍测真·首次）。MCP 经家宽 SOCKS5 出口
（`socks5h://127.0.0.1:1080`）直达；S3 知识库上传同出口，但 TLS 须钉
HTTP/1.1 ALPN（h2 会被该出口重置，代码已处理）。

| Incident | Fault type | Memory hit | memory/knowledge 命中 | Steps | Tokens (est.) | Time |
|---|---|---|---|---:|---:|---:|
| INC-001 | db_connection_pool_exhausted | no | 0 / 0 | 12 | 243 | 38.6s |
| INC-002 | disk_full_log_rotation | no | 0 / 0 | 11 | 207 | 25.7s |
| INC-003 | db_connection_pool_exhausted | **yes** | 1 / 1 | 5 | 203 | 20.2s |
| INC-004 | disk_full_log_rotation | **yes** | 1 / 1 | 5 | 184 | 19.7s |

- 步数：12→5（-58%）、11→5（-55%），与本地模拟一致。
- token 估算：243→203（-16%）、207→184（-11%）；降幅略小于本地模拟
  （-20%/-16%），因命中摘要里带真实 UUID（比本地短 id 长）。
- 耗时：首次含 memory/KB/artifact 写入与 KB 索引轮询，第二次只读检索，
  两类均下降（38.6s→20.2s、25.7s→19.7s）；绝对值受出口网络影响。
- 全程 47 次 Meko tool 调用（conversation_create×4、add_message×12、
  memory_add×12、memory_search×6、knowledgebase_search×6、
  KB 上传×2+状态轮询×3、artifact_put×2），decision traces 8 条，
  墙钟 104.3s。免费额度内一轮跑完，未循环刷。

## Meko 接入方式（已落地）

`MekoMCPStore`（`src/contextcon/memory_store.py`）方法→tool 映射
（按 tools/list 实际 schema，Meko MCP 3.2.4；所有 tool 需先有 conversation_id）：

| 接口 | Meko MCP tool |
|---|---|
| conversations | `conversation_create` / `conversation_add_message` / `conversation_get` |
| memory | `memory_add` / `memory_search`（kind/tags/run_id 存 metadata+文本头） |
| knowledge | `knowledgebase_upload_document`（预签名 S3 POST）+ 状态轮询 / `knowledgebase_search` |
| decision traces | `memory_add` kind=decision_trace（无专用 tool；检索合并本地记录保审计计数，命中判定不用本地副本） |
| artifacts | `artifact_put` 真文件 + `memory_add` 指针（kind=artifact 带 content hash；artifact 本身只能按 hash 取、无搜索） |

凭据：API key 与 datapack_id 存 `~/.agent-headed-browser/meko_key.txt` /
`meko_datapack_id.txt`（0600），或 env `MEKO_API_KEY` / `MEKO_DATAPACK_ID`；
不进代码库、不打印。传输为纯标准库 HTTPS JSON-RPC，可选 SOCKS5 出口
（`MEKO_PROXY`）。记录默认按 run_id 隔离，`run_id=None` 可关。

## 目录

```
src/contextcon/
  tickets.py        合成工单生成器（2 类故障 × 2 次）
  memory_store.py   SharedMemoryStore 接口 + 内存实现 + MekoMCPStore 真实接入
  agents/           triage.py / diagnosis.py / repair.py
  orchestrator.py   triage→diagnosis→repair 流水线 + 指标汇总
  metrics.py        前后对比指标表渲染
  models.py         AgentResult + token 估算
scripts/run_demo.py 本地模拟跑分；scripts/run_demo_meko.py 真实 Meko 跑分
tests/              unittest：记忆层 / 工单 / 全流水线
```
