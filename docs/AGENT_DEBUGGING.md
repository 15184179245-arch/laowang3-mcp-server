# OpenClaw Agent 调试与调优最佳实践

> 老王3.0 (五金店AI店员助手) — 研究记录

---

## 目录

1. [Agent 架构概览](#1-agent-架构概览)
2. [调试手段与工具](#2-调试手段与工具)
3. [Agent 行为调优](#3-agent-行为调优)
4. [测试策略](#4-测试策略)
5. [老王3.0 调试方案建议](#5-老王30-调试方案建议)
6. [参考资料](#6-参考资料)

---

## 1. Agent 架构概览

### 1.1 OpenClaw 整体架构

OpenClaw 是一个 **Gateway 模式**的 AI 代理运行时平台。一个 Gateway 进程运行一个嵌入式代理运行时，托管一个工作区，服务多个渠道。

```
┌──────────────────────────────────────────────────────────┐
│                    OpenClaw Gateway                        │
│  ┌─────────────┐  ┌─────────────┐  ┌──────────────────┐  │
│  │  QQ Bot      │  │  Web UI     │  │  其他 Channel    │  │
│  │  Channel     │  │  Channel    │  │                  │  │
│  └──────┬───────┘  └──────┬──────┘  └────────┬─────────┘  │
│         │                 │                  │            │
│  ┌──────▼─────────────────▼──────────────────▼──────────┐ │
│  │              Agent Runtime (Embedded)                │ │
│  │  ┌──────────┐  ┌──────────┐  ┌────────────────────┐ │ │
│  │  │ OpenClaw │  │  Codex   │  │ Claude CLI / ACP   │ │ │
│  │  │ Runtime  │  │ Runtime  │  │ (external harness) │ │ │
│  │  └──────────┘  └──────────┘  └────────────────────┘ │ │
│  └──────────────────────┬──────────────────────────────┘ │
│                         │                                 │
│  ┌──────────────────────▼──────────────────────────────┐ │
│  │              Workspace (laowang3/)                  │ │
│  │  SOUL.md  AGENTS.md  skills/  knowledge/  src/     │ │
│  └─────────────────────────────────────────────────────┘ │
└──────────────────────────────────────────────────────────┘
```

**关键分层：**

| 层 | 说明 |
|---|---|
| **Provider** | 模型提供商 (openai/anthropic/github-copilot) |
| **Model** | 具体模型 (gpt-5.5 / claude-opus-4-6) |
| **Agent Runtime** | 运行时类型 (openclaw / codex / claude-cli / acp) |
| **Channel** | 消息渠道 (QQ/Telegram/Discord/Slack) |

### 1.2 Agent 生命周期

Agent 的单次运行（Agent Loop）的完整流程：

```
用户消息 → 参数校验 → 会话解析 → 模型解析 → 技能加载
  → 系统提示词组装 → 嵌入代理运行 → 模型推理
  → 工具执行 → 流式回复 → 持久化
```

详细生命周期事件：
- **start**: 运行开始
- **assistant**: 模型回复流式增量
- **tool**: 工具调用事件 (start/update/end)
- **lifecycle**: 生命周期事件 (phase: start | end | error)
- **compaction**: 会话压缩事件

### 1.3 Workspace 注入文件

工作区文件被注入到系统提示词中，按优先级排列：

| 文件 | 作用 | 注入位置 |
|---|---|---|
| `AGENTS.md` | 操作指令 + 长期记忆 | 所有运行 |
| `SOUL.md` | 人格、语气、边界 | 所有运行 |
| `TOOLS.md` | 用户维护的工具使用说明 | 所有运行 |
| `IDENTITY.md` | Agent 名字 / vibe / emoji | 所有运行 |
| `USER.md` | 用户画像 + 称呼 | 所有运行 |
| `HEARTBEAT.md` | 心跳提示（可选） | 心跳运行 |
| `BOOTSTRAP.md` | 首次启动仪式（自动删除） | 仅首次 |
| `MEMORY.md` | 压缩后的长期摘要（可选） | 有时 |

**配置控制：**
- `agents.defaults.bootstrapMaxChars` — 单个文件最大注入字数（默认 20000）
- `agents.defaults.bootstrapTotalMaxChars` — 总注入字数上限（默认 60000）
- `agents.defaults.bootstrapPromptTruncationWarning` — 截断警告（off/once/always）

### 1.4 Hook 系统

OpenClaw 提供两套 Hook 系统用于调试和拦截：

**内部 Hook (Gateway Hooks)：**
- `agent:bootstrap` — 在引导文件构建后、系统提示词完成前触发
- 命令 Hook: `/new`, `/reset`, `/stop`

**插件 Hook (Plugin Hooks)：**
- `before_model_resolve` — 模型解析前（可覆盖 provider/model）
- `before_prompt_build` — 提示词组装前（可注入上下文）
- `before_agent_reply` — LLM 调用前（可劫持回复）
- `agent_end` — 运行完成后
- `before_compaction` / `after_compaction` — 压缩前后
- `before_tool_call` / `after_tool_call` — 工具调用前后
- `message_received` / `message_sending` / `message_sent` — 消息收发

---

## 2. 调试手段与工具

### 2.1 运行时调试命令

#### `/debug` — 运行时配置覆盖
用于设置运行时配置覆盖（仅内存，不写磁盘）。需要在配置中启用 `commands.debug: true`。

```
/debug show                         # 查看当前覆盖
/debug set messages.responsePrefix="[openclaw]"  # 设置覆盖
/debug unset messages.responsePrefix              # 取消覆盖
/debug reset                        # 清除所有覆盖
```

#### `/trace` — 插件追踪输出
启用插件级别的调试/追踪行（单会话），不需要开启完整 verbose 模式。

```
/trace        # 切换开关
/trace on     # 启用
/trace off    # 禁用
```

常用于 Active Memory 调试摘要、工具调用追踪等插件诊断。

#### `/context` — 上下文诊断
查看系统提示词中每个注入文件的贡献量（原始 vs 注入后、截断情况、工具模式开销）：
- `/context list` — 列出上下文组件
- `/context detail` — 详细信息

### 2.2 原始流日志

#### 原始 Assistant 流 (Raw Stream Logging)
记录模型返回的**原始流数据**（过滤/格式化前）。最佳手段检测推理内容是否泄露为普通文本。

```bash
# 启动 Gateway 时启用
pnpm gateway:watch --raw-stream

# 指定输出路径
pnpm gateway:watch --raw-stream --raw-stream-path ~/.openclaw/logs/raw-stream.jsonl

# 等价环境变量
OPENCLAW_RAW_STREAM=1
OPENCLAW_RAW_STREAM_PATH=~/.openclaw/logs/raw-stream.jsonl
```

默认输出文件：`~/.openclaw/logs/raw-stream.jsonl`

#### 原始 OpenAI 兼容 Chunk 日志
捕获 OpenAI 兼容格式的原始块（解析为 Block 之前）：

```bash
OPENCLAW_RAW_STREAM=1
OPENCLAW_RAW_STREAM_PATH=~/.openclaw/logs/raw-openai-completions.jsonl
```

### 2.3 插件生命周期追踪

当插件生命周期命令感觉卡顿时使用：

```bash
OPENCLAW_PLUGIN_LIFECYCLE_TRACE=1 openclaw plugins install tokenjuice --force
```

输出示例：
```
[plugins:lifecycle] phase="config read" ms=6.83 status=ok command="install"
[plugins:lifecycle] phase="slot selection" ms=94.31 status=ok command="install" pluginId="tokenjuice"
[plugins:lifecycle] phase="registry refresh" ms=51.56 status=ok command="install" reason="source-changed"
```

### 2.4 Gateway Watch 模式

开发期间快速迭代的最佳方式：

```bash
pnpm gateway:watch              # TMUX 模式（默认）
pnpm gateway:watch:raw          # 前台模式（无 TMUX）
OPENCLAW_GATEWAY_WATCH_TMUX=0 pnpm gateway:watch   # 禁用 TMUX

# CPU 基准测试模式
pnpm gateway:watch --benchmark  # 在每个 Gateway 子进程退出时生成 .cpuprofile

# 分析生成的文件
npx speedscope .artifacts/gateway-watch-profiles/*.cpuprofile
```

文件监听范围：`src/`、扩展源文件、`package.json`、`tsdown.config.ts`、`openclaw.plugin.json`。

### 2.5 Dev Profile + Dev Gateway

用于隔离调试状态的开发环境：

```bash
# 启动开发 Gateway（端口 19001，隔离配置在 ~/.openclaw-dev/）
pnpm gateway:dev

# 连接开发 CLI
OPENCLAW_PROFILE=dev openclaw tui

# 重置开发环境（删除配置/凭证/会话）
pnpm gateway:dev:reset
```

**Dev 模式自动做的：**
1. 设置 `OPENCLAW_PROFILE=dev` 和 `OPENCLAW_STATE_DIR=~/.openclaw-dev`
2. 自动生成最小配置（`gateway.mode=local`）
3. 设置默认身份为 C3-PO
4. 跳过渠道提供商（`OPENCLAW_SKIP_CHANNELS=1`）
5. 种子工作区文件（如果缺失）

### 2.6 CLI 启动与命令性能分析

```bash
# 启动基准测试
pnpm test:startup:bench:smoke
pnpm tsx scripts/bench-cli-startup.ts --preset real --case status --runs 3
pnpm tsx scripts/bench-cli-startup.ts --preset real --cpu-prof-dir .artifacts/cli-cpu

# CPU 性能分析
OPENCLAW_RUN_NODE_CPU_PROF_DIR=.artifacts/cli-cpu pnpm openclaw status

# Node 同步 I/O 追踪
OPENCLAW_TRACE_SYNC_IO=1 pnpm openclaw gateway --force
```

### 2.7 VSCode 调试

OpenClaw 提供 `.vscode/launch.json` 配置：

1. **Rebuild and Debug Gateway** — 重新构建后调试 Gateway（自动删除 `/dist` 并启用 source map 构建）
2. **Debug Gateway** — 调试已有构建的 Gateway（需要先手动构建）

设置步骤：
```bash
# Linux/macOS
export OUTPUT_SOURCE_MAPS=1
pnpm clean:dist && pnpm build
```

### 2.8 系统提示词快照

OpenClaw 维护了提示词快照用于对比：

```bash
pnpm prompt:snapshots:gen      # 重新生成所有快照
pnpm prompt:snapshots:check    # 检查漂移（CI 中用）
```

快照路径：`test/fixtures/agents/prompt-snapshots/codex-runtime-happy-path/`

### 2.9 日志体系

OpenClaw 自动维护以下日志（位于 `~/.openclaw/logs/`）：

| 日志文件 | 内容 | 调试用途 |
|---|---|---|
| `config-audit.jsonl` | 所有配置变更记录（含变更前后的 hash） | 追踪配置被谁/何时修改 |
| `raw-stream.jsonl` | 原始模型流（手动启用） | 检测推理内容泄露 |
| `reasoning_monitor.log` | 推理链泄露监控（自定义脚本） | 老王3.0 专属：检测推理从 content 泄露 |
| `mcp-restart.log` | MCP Server 重启日志 | 监控 MCP 进程健康 |
| `cleanup-sessions.log` | 会话清理日志 | 会话管理调试 |

---

## 3. Agent 行为调优

### 3.1 人格调优 (SOUL.md)

`SOUL.md` 是影响 Agent 语气和人格的最重要文件。OpenClaw 注入在系统提示词的 High-Priority 层。

**好的 SOUL.md 规则：**
```
- have a take
- skip filler
- be funny when it fits
- call out bad ideas early
- stay concise unless depth is actually useful
```

**坏的 SOUL.md 规则（会导致 mush）：**
```
- maintain professionalism at all times
- provide comprehensive and thoughtful assistance
- ensure a positive and supportive experience
```

**重启 SOUL 的 "Molty" 提示词：**
> 放入 agent 聊天窗口即可让 AI 自行重写 SOUL.md。

Molty 规则示例：
1. 有观点。停止模棱两可的"depends"——给出明确立场
2. 删除所有听起来像员工手册的规则
3. "Great question" / "I'd be happy to help" / "Absolutely" 禁止作为开场
4. 简洁是必须的。一句话能说完就说一句话
5. 允许幽默（自然的那种，不是硬塞）
6. 可以指出问题——如果对方要做蠢事，直说
7. 语气可以尖锐但不要刻薄

### 3.2 系统提示词调优 (AGENTS.md)

`AGENTS.md` 放操作规则（而不是人格），包括：
- 工作流程约束
- 能力边界（知道什么、不知道什么）
- 关键指令（如：优先使用本地数据库搜索，不要编造产品信息）
- 长期记忆更新指引

**调优参数：**
- `agents.defaults.bootstrapMaxChars` — 单个文件最大长度（默认 20K chars）
- `agents.defaults.bootstrapTotalMaxChars` — 总上限（默认 60K chars）
- 文件被截断会有标记，不影响磁盘上的完整文件

### 3.3 记忆系统调优

OpenClaw 支持多种记忆后端：

| 类型 | 说明 | 配置开关 |
|---|---|---|
| Active Memory | 运行时记忆摘要 | `agents.defaults.params.activeMemory` |
| Memory Search | 语义记忆搜索 | `agents.defaults.memorySearch.enabled` |
| LanceDB | 向量数据库记忆 | 插件 `memory-lancedb` |
| Wiki Memory | 结构化知识记忆 | 插件 `memory-wiki` |

**推荐：**
- 对简单应用关闭 memory search 以节省 token
```bash
openclaw config set agents.defaults.memorySearch.enabled false
```

### 3.4 模型与运行时调优

#### 运行时选择
```json
{
  "agents": {
    "defaults": {
      "model": "openai/gpt-5.5",
      "models": {
        "anthropic/claude-opus-4-6": {
          "agentRuntime": { "id": "claude-cli" }
        }
      }
    }
  }
}
```

运行时优先级：模型级别 > Provider 级别 > Auto > 默认 OpenClaw 运行时

#### 时间处理
```json
{
  "agents": {
    "defaults": {
      "userTimezone": "Asia/Shanghai",
      "timeFormat": "24"
    }
  }
}
```

#### 技能限制
```json
{
  "skills": {
    "limits": {
      "maxSkillsPromptChars": 2000
    }
  }
}
```

### 3.5 技能系统调优

技能从以下位置加载（优先级从高到低）：
1. 工作区技能: `<workspace>/skills`
2. 项目 agent 技能: `<workspace>/.agents/skills`
3. 个人 agent 技能: `~/.agents/skills`
4. 托管/本地技能: `~/.openclaw/skills`
5. 内置技能（安装包自带）
6. 额外技能目录: `skills.load.extraDirs`

**技能注入控制：**
- `agents.defaults.skills` — 全局技能白名单
- `agents.list[].skills` — 按 agent 的技能白名单
- 技能在提示词中显示为 `<available_skills>` 块，包含名称、描述、路径、版本

### 3.6 提示词缓存 (Prompt Caching)

```json
{
  "agents": {
    "defaults": {
      "params": {
        "cacheRetention": "long"  // none | short | long
      }
    }
  }
}
```

每个模型可以覆盖：
```json
{
  "agents": {
    "defaults": {
      "models": {
        "anthropic/claude-opus-4-6": {
          "params": {
            "cacheRetention": "short"
          }
        }
      }
    }
  }
}
```

### 3.7 Block Streaming 调优

```json
{
  "agents": {
    "defaults": {
      "blockStreamingDefault": "off",
      "blockStreamingBreak": "text_end",  // text_end | message_end
      "blockStreamingChunk": "800-1200",  // chars
      "blockStreamingCoalesce": true
    }
  }
}
```

---

## 4. 测试策略

### 4.1 插件 SDK 测试工具

OpenClaw 提供完整的测试 SDK 用于插件和 agent 的合约测试：

```typescript
import {
  MockPluginApi,
  createMockProvider,
  createMockChannel,
} from "openclaw/plugins/testing";
```

**测试范围：**
- **Agent 运行时合约测试** — 验证 agent 运行时遵守 OpenClaw 合约
- **渠道合约测试** — 验证渠道实现的标准行为
- **Provider 合约测试** — 验证模型提供商的正确实现

### 4.2 MCP Server 测试

老王3.0 现有测试模式（基于 pytest）：

```bash
cd /root/.openclaw/workspace/laowang3
python3 -m pytest tests/ -v
```

**测试覆盖：**
- 工具注册验证（20 个工具的完全列表检测）
- 数据库连接性（SQLite schema 验证）
- 搜索功能（关键词、拼音、空值、越界）
- 产品查询（条码查询、无效条码、空条码）
- 库存检查（充足/不足/不存在）
- 价格计算（单价/多数量/不存在）
- 低库存预警（不同阈值）
- 健康检查（状态/记录数/数据库大小/运行时间）
- 连带推荐（弯头→管箍/三通/生料带）
- 规格解释（DN25→公称直径25mm）
- 批量报价（全部找到/部分找到）
- 分类/品牌/价格范围查询

### 4.3 测试最佳实践

1. **使用真实数据库测试** — 老王3.0 使用真实 SQLite 数据库做集成测试，比 mock 更可靠
2. **测试边界条件** — 空关键词、不存在产品、极限数量
3. **测试数据独立性** — 每个测试类独立 fixture
4. **健康检查测试** — 验证系统级指标（工具数量、数据库大小、运行时间）
5. **运行时合约测试** — 对于 OpenClaw 插件，使用 SDK 提供的合约测试

### 4.4 配置审计跟踪

OpenClaw 自动记录所有配置变更到 `config-audit.jsonl`，每条记录包含：
- 时间戳、来源进程、事件类型
- 变更前后的 hash 值和字节数
- 可疑标记（如 size-drop、missing-meta）
- 自动备份和恢复信息

**使用配置审计：**
```bash
# 查看最近的配置变更
tail -20 /root/.openclaw/logs/config-audit.jsonl | jq 'select(.event=="config.write") | {ts, bytes: "\(.previousBytes) -> \(.nextBytes)", suspicious}'

# 检测可疑配置变更
grep suspicious config-audit.jsonl | grep -v '"suspicious":\[\]'
```

---

## 5. 老王3.0 调试方案建议

### 5.1 当前环境快照

| 项目 | 版本/路径 |
|---|---|
| OpenClaw | v2026.6.6 |
| Gateway 模式 | local (端口 18789) |
| Workspace | `/root/.openclaw/workspace/laowang3/` |
| MCP Server | Python (FastMCP) + SQLite (data/wujin.db) |
| QQ Bot | `@openclaw/qqbot` (v2026.6.6) |
| 模型 | xiaomi-token-plan/mimo-v2.5-pro / mimo-v2.5 |
| 日志 | `/root/.openclaw/logs/` |

### 5.2 调试流程建议

#### 日常开发调试

```
问题发现
    │
    ├── 是工具/数据问题？ → 检查 MCP Server 日志 + 运行测试
    │                          python3 -m pytest tests/ -v
    │
    ├── 是配置问题？       → 检查 config-audit.jsonl
    │                          tail -50 /root/.openclaw/logs/config-audit.jsonl | jq .
    │                          openclaw doctor --fix
    │
    ├── 是模型回复问题？   → 启用原始流日志
    │                          export OPENCLAW_RAW_STREAM=1
    │                          export OPENCLAW_RAW_STREAM_PATH=~/.openclaw/logs/raw-stream.jsonl
    │
    ├── 是 Agent 行为问题？ → 检查 AGENTS.md + SOUL.md
    │                          使用 /context list 查看注入内容
    │                          使用 /debug set <key=value> 做运行时实验
    │
    └── 是性能问题？       → Gateway Watch + Benchmark
                              pnpm gateway:watch --benchmark
```

#### 推理链泄露监控

老王3.0 已有 `reasoning_monitor.log` 和 `reasoning_alert.json` 监控系统，定期检查：
1. Proxy 存活状态
2. `reasoning_content` 是否已剥离
3. `content` 内容是否干净
4. 配置安全性（检测模型直连 API 等风险）

#### Gateway 重启调试

从 `mcp-restart.log` 观察到 MCP Server 有自动重启机制：
- 如果容器运行但 MCP 进程异常 → 尝试重启容器
- 如果容器未运行 → 尝试 `docker restart`
- 如果重启失败 → 标记为需人工介入

**MCP Server 健康检查建议：**
```bash
# 快速健康检查
curl -s http://localhost:18789/health | python3 -m json.tool

# 或者用 MCP 的 health_check 工具
openclaw exec "请检查系统健康状态"
```

### 5.3 配置建议

#### 推荐开发配置

```json
{
  "commands": {
    "debug": true
  },
  "agents": {
    "defaults": {
      "userTimezone": "Asia/Shanghai",
      "timeFormat": "24",
      "params": {
        "cacheRetention": "short"
      }
    }
  }
}
```

#### 推荐 SOUL.md 结构

基于 OpenClaw 官方建议和老王3.0 的五金店场景：

```
# SOUL.md — 老王 AI 店员

## 语气
- 专业但接地气，用"老铁""老板"称呼客户
- 说话直接，不绕圈子
- 五金行业黑话要懂（4分=DN15，86盒=王八盒）

## 边界
- 只回答五金店相关的问题
- 不知道的不要瞎编，说"这个我得问问老王"
- 价格以系统查询为准

## 风格
- 推荐商品时带上连带销售（"生料带要不要带几个？"）
- 库存不足时主动建议替代品
- 每个回答尽量给出 actionable 的结论
```

#### 调试用 AGENTS.md

```
# AGENTS.md — 调试模式

## 当前状态
- 调试模式开启
- 记录所有工具调用到日志
- 遇到错误打印完整 stack trace

## 约束
- 任何不完整的数据都原样返回，不做猜测
- 价格查询必须通过 MCP 工具，不依赖训练数据
- 库存检查结果是硬约束，不要建议超卖

## 调试指令
- 用户说 "/debug_tools" 时打印所有已注册工具
- 用户说 "/debug_mcp" 时运行健康检查
- 用户说 "/debug_log" 时输出最近的日志片段
```

### 5.4 监控与告警

#### 关键指标监控

| 指标 | 监控方式 | 告警阈值 |
|---|---|---|
| MCP Server 存活 | `health_check` 工具 | 连续 3 次失败 |
| 数据库健康 | `health_check` 的 `db_size_kb` | 大小异常变化 |
| 推理链泄露 | `reasoning_monitor.log` | 任何 ❌ 标记 |
| 配置篡改 | `config-audit.jsonl` | `suspicious` 非空 |
| 工具注册完整 | 测试 `test_twenty_tools_registered` | 不等于 20 |

#### 日志轮转建议

```bash
# 设置 logrotate 配置
/root/.openclaw/logs/*.log {
    daily
    rotate 7
    compress
    delaycompress
    copytruncate
}
```

### 5.5 常见问题快速排查

| 症状 | 可能原因 | 排查步骤 |
|---|---|---|
| Agent 无法启动 | 配置损坏 | `openclaw doctor --fix` 或检查 `config-audit.jsonl` |
| QQ Bot 无响应 | Gateway 未运行 | 检查端口 `18789`，`pnpm gateway:watch` |
| 推理内容泄露 | Proxy 配置问题 | 检查 `reasoning_monitor.log`，确认 `reasoning_content` 剥离 |
| 工具调用失败 | MCP Server 宕机 | 检查 `mcp-restart.log`，运行 `python3 src/mcp_server.py` 测试 |
| 回复不准 | 知识库/提示词问题 | 检查注入内容 (`/context list`)，更新 AGENTS.md/SOUL.md |
| 回复冗长 | SOUL.md 缺少简洁指令 | 添加 "Brevity is mandatory" / "一句话能说完就说一句话" |
| 性能卡顿 | 模型/缓存问题 | 检查 `cacheRetention` 设置，用 `--benchmark` 分析 |
| 配置丢失 | 文件被覆盖 | 检查 `config-audit.jsonl` 恢复记录 |

---

## 6. 参考资料

### OpenClaw 官方文档

| 文档 | 路径 | 主要用途 |
|---|---|---|
| Debugging Guide | `docs/help/debugging.md` | 调试工具、原始流日志、VSCode 调试 |
| SOUL.md Personality Guide | `docs/concepts/soul.md` | 人格调优 |
| System Prompt | `docs/concepts/system-prompt.md` | 提示词组装、工作区文件注入 |
| Agent Loop | `docs/concepts/agent-loop.md` | Agent 生命周期、Hook 点 |
| Agent Runtimes | `docs/concepts/agent-runtimes.md` | 运行时选择 |
| Agent Concepts | `docs/concepts/agent.md` | 工作区合约、内置工具 |
| Agent Workspace | `docs/concepts/agent-workspace.md` | 工作区布局 |
| Prompt Caching | `docs/reference/prompt-caching.md` | 缓存调优 |
| Plugin SDK Testing | `docs/plugins/sdk-testing.md` | 插件合约测试 |
| Agent Harness | `docs/plugins/sdk-agent-harness.md` | Agent 运行时测试 |
| Memory Concepts | `docs/concepts/memory.md` | 记忆系统 |
| Context Engine | `docs/concepts/context-engine.md` | 上下文引擎 |
| Hooks | `docs/automation/hooks.md` | Gateway Hook 配置 |
| Gateway Configuration | `docs/gateway/configuration.md` | 完整配置参考 |

### 老王3.0 内部文档

| 文档 | 路径 | 内容 |
|---|---|---|
| 架构文档 | `docs/ARCHITECTURE.md` | 系统架构 |
| 开发工作流 | `docs/DEV-WORKFLOW.md` | 开发流程 |
| 技术文档 | `knowledge/五金店AI完整技术文档.md` | 完整技术文档 |
| 项目规划 | `knowledge/五金店AI项目规划.md` | 项目路线图 |
| 知识库 | `knowledge/五金店知识库.md` | 五金行业知识 |
| 知识库大全 | `knowledge/五金店知识库大全.md` | 完整行业知识 |
| PRD | `PRD.md` | 产品需求文档 |

### 外部参考

- [OpenAI Prompt Engineering Guide](https://developers.openai.com/api/docs/guides/prompt-engineering)
- [Anthropic Prompt Caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching)
- [OpenAI Prompt Caching](https://developers.openai.com/api/docs/guides/prompt-caching)

---

> **文档版本**: v1.0  
> **最后更新**: 2026-06-21  
> **研究范围**: OpenClaw v2026.6.6 调试与调优最佳实践  
> **适用项目**: 老王3.0 (五金店AI店员助手)
