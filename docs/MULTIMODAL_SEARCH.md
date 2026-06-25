# 老王3.0 多模态图片搜索 —— 技术调研报告

> 版本: v1.0
> 日期: 2026-06-21
> 目标: 客户拍照 → AI识别 → 库存匹配 → 返回结果+货架位置

---

## 目录

1. [MiMo 图像理解能力分析](#1-mimo-图像理解能力分析)
2. [QQ Bot 图片处理管线](#2-qq-bot-图片处理管线)
3. [三种架构方案对比](#3-三种架构方案对比)
4. [推荐方案与实施步骤](#4-推荐方案与实施步骤)
5. [集成到现有 MCP Server](#5-集成到现有-mcp-server)
6. [延迟预算分析](#6-延迟预算分析)
7. [容错与降级策略](#7-容错与降级策略)
8. [可行性评估](#8-可行性评估)

---

## 1. MiMo 图像理解能力分析

### 1.1 环境确认

从 `openclaw.json` 可知当前环境:

| 项目 | 值 |
|------|-----|
| Provider | `xiaomi-token-plan` |
| Base URL | `https://token-plan-sgp.xiaomimimo.com/v1` |
| API 协议 | OpenAI-compatible (`openai-completions`) |
| 文本模型 | `xiaomi-token-plan/mimo-v2.5-pro` (text only, reasoning) |
| 多模态模型 | **`xiaomi-token-plan/mimo-v2.5`** (text + **image**) |
| 上下文窗口 | 1,048,576 tokens |
| 最大输出 | 32,000 tokens |

### 1.2 关键发现

**mimo-v2.5 支持图片输入，mimo-v2.5-pro 不支持。**

这是整个方案的基础：
- `mimo-v2.5` → `input: ["text", "image"]` ✅ 多模态
- `mimo-v2.5-pro` → `input: ["text"]` ❌ 纯文本

> ⚠️ **重要**: 如果需要对图片提问，必须使用 `mimo-v2.5` 模型，而不是默认的 `mimo-v2.5-pro`。

### 1.3 API 调用格式

MiMo 使用标准的 OpenAI 多模态格式:

**图片 URL 方式:**
```json
{
  "model": "mimo-v2.5",
  "messages": [
    {
      "role": "user",
      "content": [
        {
          "type": "image_url",
          "image_url": {
            "url": "https://example.com/photo.jpg"
          }
        },
        {
          "type": "text",
          "text": "这是什么五金件？请给出品名和规格"
        }
      ]
    }
  ]
}
```

**Base64 方式 (本地图片):**
```json
{
  "type": "image_url",
  "image_url": {
    "url": "data:image/jpeg;base64,/9j/4AAQ..."
  }
}
```

### 1.4 支持能力矩阵

| 能力 | 支持情况 | 备注 |
|------|---------|------|
| 图片描述 | ✅ 强 | 能详细描述物品外观、颜色、材质 |
| 物体识别 | ✅ 强 | 能识别常见五金件（弯头、三通、阀门等） |
| 文字提取 (OCR) | ✅ 有 | 能读取产品包装上的文字、规格标记 |
| 规格判断 (DN15 vs DN20) | ⚠️ 需要引导 | 如果不提示对比尺寸，可能只说"弯头" |
| 材质识别 | ✅ 可 | 能区分不锈钢、镀锌、PVC等 |
| 多图对比 | ✅ 支持 | 可一次传多张图要求对比 |
| 低质量图片 | ⚠️ 降级 | 模糊/暗光仍能识别大类，细节可能丢失 |

### 1.5 图片限制

| 限制项 | 值 |
|--------|-----|
| 支持格式 | JPEG, PNG, GIF, WebP, BMP |
| 单图最大尺寸 | 50 MB (URL 或 Base64) |
| 多图支持 | 受 context window 限制 |
| Token 计算 | 按分辨率缩放 (详见下方) |

**图片 Token 计算规则:**
- Patch Size: 16px
- Spatial Merge: 2×2
- 图片先缩放到合法尺寸 (h_bar × w_bar)
- Token = (grid_t × grid_h × grid_w) / (SPATIAL_MERGE_SIZE²)
- 例如 1080p 图片约消耗 1024 tokens

### 1.6 在 OpenClaw 中的原生支持

OpenClaw 已有完整的 `tools.media` 媒体理解系统：

- 通过 `tools.media.image.models` 配置图片理解模型
- 可设置 provider 模型或 CLI fallback
- 支持自动降级（模型失败 → 跳过 → 原图仍传给 Agent）
- 当 Agent 的主模型本身就是多模态时，跳过 `[Image]` 摘要块，直接把原图传给模型

**关键优势**: 因为 QQ Bot Agent 可以调用 `mimo-v2.5`，而且平台已有小米 provider 配置，我们可以直接利用 OpenClaw 自带的媒体理解能力，无需额外写代码。

---

## 2. QQ Bot 图片处理管线

### 2.1 图片接收流程

```
用户发图到 QQ
    ↓
QQ Bot API (WebSocket Gateway)
    ↓
OpenClaw qqbot-channel 插件
    ↓
下载图片到 local storage:
  /root/.openclaw/media/qqbot/downloads/<filename>.jpg
    ↓
注入到 Agent 消息：
  - {{MediaPath}} = 本地文件路径
  - {{MediaUrl}}  = openclaw://media/... 伪 URL
    ↓
Agent Loop 处理
    ↓  （如果配置了 tools.media.image）
图片理解 → [Image] 摘要块 / 或原图直接传给多模态模型
    ↓
Agent 调用 MCP tools → 返回搜索结果
```

### 2.2 Media Understanding 触发链

当用户发图时，按以下优先级处理图片：

1. **主动回复模型** 如果是多模态（如 `mimo-v2.5`），直接把原图传给模型，不走 `[Image]` 摘要
2. 如果主动模型是纯文本（`mimo-v2.5-pro`），尝试 `tools.media.image` 配置的模型生成摘要
3. Agent 收到 `[Image]` 摘要块 + 用户文字，据此理解内容并调用工具

### 2.3 SOUL.md 中已有的图片规则

第5条: `用户先发图再提问，问题针对图中商品，先描述图中内容再回答`

这说明 Agent 已经具备处理图片的意识，只需接入多模态能力即可。

### 2.4 QQ 平台图片限制

| 限制项 | 值 |
|--------|-----|
| 图片大小 | ≤ 100 MB (QQ Bot API) |
| 格式 | JPEG/PNG/GIF |
| 群聊图片 | 自动压缩，通常 ≤ 1MB |
| 私聊图片 | 原图质量 |

---

## 3. 三种架构方案对比

### 方案 A: MiMo 视觉描述 → 关键词搜索 (推荐)

```
┌─────────────────────────────────────────────────────────────┐
│  QQ Bot                                                        │
│  用户发图 → [DN20 不锈钢弯头.jpg] + "帮我查这个有吗"          │
└──────────────────────────┬──────────────────────────────────┘
                           │
                           ▼
┌─────────────────────────────────────────────────────────────┐
│  OpenClaw Agent (mimo-v2.5 多模态模型)                       │
│  直接接收原图，理解图片内容                                    │
│  输出: "这是 DN20 不锈钢弯头"                                 │
│                                                               │
│  ⚡ 自动调用 MCP Tool:                                        │
│  search_products(keyword="不锈钢弯头 DN20")                   │
└──────────────────────────┬──────────────────────────────────┘
                           │
                           ▼
┌─────────────────────────────────────────────────────────────┐
│  MCP Server (mcp_server.py)                                  │
│  7层搜索链 → 匹配到产品                                      │
│  返回: [{name, spec, stock, price, location}]                │
└──────────────────────────┬──────────────────────────────────┘
                           │
                           ▼
┌─────────────────────────────────────────────────────────────┐
│  Agent 组织回复 → QQ Bot 回复                                 │
│  "兄弟，盘好了：                                             │
│   ● 不锈钢弯头 DN20 | 库存:86 | ¥3.5 | B-2-3-5              │
│   要生料带不？3块一卷"                                       │
└─────────────────────────────────────────────────────────────┘
```

**优点:**
- 零额外组件（无需向量库、无需 embedding 服务）
- 完全利用现有 7层搜索链
- Agent 直接理解图片，无需中转摘要
- 修改量最小（仅需配置 tools.media 或切换模型）
- 延迟可控（模型看图 + 单次搜索）

**缺点:**
- 关键词提取准确度依赖模型能力
- 相似规格区分需要精心设计 prompt
- 每次调用消耗图片 tokens（~1024 tokens/图）

### 方案 B: 图片 Embedding → 向量搜索

```
┌─────────────────────────────────────────────────────────────┐
│  QQ Bot → 用户发图                                           │
└──────────────────────────┬──────────────────────────────────┘
                           ▼
┌─────────────────────────────────────────────────────────────┐
│  MCP Server (新模块)                                         │
│  1. 接收图片 → Base64 → 调 MiMo API                           │
│  2. 让 MiMo 生成图片的 embedding 或详细描述                    │
│  3. 用描述/keywords 做向量搜索                                 │
│     (需要引入向量库，如 chromadb/sqlite-vss)                  │
└──────────────────────────┬──────────────────────────────────┘
                           ▼
┌─────────────────────────────────────────────────────────────┐
│  向量数据库 → 相似度排序 → 返回 Top-5                        │
└──────────────────────────┬──────────────────────────────────┘
                           ▼
┌─────────────────────────────────────────────────────────────┐
│  Agent → 回复结果                                             │
└─────────────────────────────────────────────────────────────┘
```

**优点:**
- 理论上搜索精度最高
- 可处理"说不上名字但看起来像"的情况

**缺点:**
- ❌ 需要额外组件（向量数据库、embedding pipeline）
- ❌ 需要为每个商品预生成 embedding（产品照片）
- ❌ 实际五金店照片千差万别，预生成 embedding 不现实
- ❌ 维护成本高（新款到货要拍照、生成 embedding）
- ❌ 延迟高（向量检索 + MiMo 调用）
- ❌ 当前没有现成的图片 embedding 模型可用

### 方案 C: MiMo 描述 → jieba 分词 → 7层搜索链

```
┌─────────────────────────────────────────────────────────────┐
│  QQ Bot → 用户发图                                           │
└──────────────────────────┬──────────────────────────────────┘
                           ▼
┌─────────────────────────────────────────────────────────────┐
│  MCP Server 新工具: search_by_image                          │
│  1. 接收图片路径或 Base64                                     │
│  2. 调 MiMo API → 获取结构化描述 ("不锈钢弯头 DN20")          │
│  3. jieba 分词提取关键词 ["不锈钢", "弯头", "DN20"]           │
│  4. 按优先级组合搜索:                                         │
│     - 完整描述 →  "不锈钢弯头 DN20"                           │
│     - 品名+规格 → "弯头" + "DN20"                            │
│     - 品名降级 → "弯头"                                       │
│     - 材质匹配 → "不锈钢"                                     │
│  5. 返回结果集                                                │
└──────────────────────────┬──────────────────────────────────┘
                           ▼
┌─────────────────────────────────────────────────────────────┐
│  Agent → 回复结果                                             │
└─────────────────────────────────────────────────────────────┘
```

**优点:**
- 搜索逻辑可控、可调试
- 不需要专用 embedding 向量库
- 精确关键词组合提高匹配率
- 与现有 7层搜索链互补

**缺点:**
- 多一次 API 调用（MiMo 看图 + 搜索是两次）
- 需要实现新的 MCP tool
- 灵活性不如方案 A（Agent 直接理解）

### 对比总结

| 维度 | 方案 A (推荐) | 方案 B (向量) | 方案 C (MCP侧) |
|------|:---:|:---:|:---:|
| 开发工作量 | **低** | 高 | 中 |
| 维护成本 | **低** | 高 | 中 |
| 搜索精度 | **高** | 最高 | 高 |
| 延迟 | **快** | 慢 | 中 |
| 额外依赖 | **无** | 向量库 | 无 |
| 灵活性 | **高** | 中 | 中 |
| 可调试性 | 中 | 低 | **高** |
| 图片 Token 消耗 | 每图消耗 | 每图消耗 | 每图消耗 |

---

## 4. 推荐方案与实施步骤

### 推荐: 方案 A + 方案 C 混合

**核心思路**: 以方案 A 为主流程（Agent 直接看多模态），同时新增一个 `search_by_image` MCP tool 作为方案 C 的补充，用于：

1. Agent 主动决定是否需要先让 MiMo 看图再搜索
2. 搜索兜底（Agent 不调用时，图片搜索结果作为 fallback）
3. 精确规格匹配（通过结构化描述后，用 jieba 拆词精确匹配）

### 实施步骤

#### 第1步: 配置 OpenClaw 媒体理解（2天）

```json5
// 在 agents.defaults 中配置
{
  "agents": {
    "defaults": {
      "model": {
        "primary": "xiaomi-token-plan/mimo-v2.5-pro",   // 聊天用（文本快）
        "fallbacks": ["xiaomi-token-plan/mimo-v2.5", ...]
      }
    }
  },
  "tools": {
    "media": {
      "image": {
        "enabled": true,
        "maxBytes": 10485760,     // 10MB
        "maxChars": 1000,
        "models": [
          {
            "provider": "xiaomi-token-plan",
            "model": "mimo-v2.5",
            "maxBytes": 20971520,  // 20MB
            "timeoutSeconds": 30
          }
        ]
      }
    }
  }
}
```

或者更简单：Agent 主模型直接使用 `mimo-v2.5`（多模态），这样图片直接传给模型，无需 `[Image]` 摘要块。

```json5
{
  "agents": {
    "defaults": {
      "model": {
        "primary": "xiaomi-token-plan/mimo-v2.5",  // 多模态主模型
        "fallbacks": ["xiaomi-token-plan/mimo-v2.5-pro", ...]
      }
    }
  }
}
```

> ⚠️ 注意: `mimo-v2.5` 比 `mimo-v2.5-pro` 便宜（¥0.4/M vs ¥1/M），但推理能力稍弱。
> 权衡：纯文本对话用小而快的模型，看图时再切到多模态模型。
> 推荐方案：主模型保留 `mimo-v2.5-pro`，配合 `tools.media.image` 用 `mimo-v2.5` 看图。

#### 第2步: 新增 MCP Tool `search_by_image`（2天）

在 `mcp_server.py` 中新增一个工具，实现方案 C 的核心逻辑：

**Tool 设计:**
```
Tool: search_by_image(description: str, specs: list[str] = [])
  - 接收 MiMo 已经看图片后提取的结构化描述
  - 或者接收 Agent 直接传递的关键词
  - 用 jieba 分词拆解关键词
  - 按优先级组合搜索（完整→拆词→降级）
  - 返回匹配结果 + 货架位置
```

参考代码架构:

```python
@mcp.tool(description="Search products by image description. Call AFTER MiMo has identified the item.")
def search_by_image(description: str, specs: list[str] = None) -> dict:
    """
    根据图片识别的结果搜索商品。
    
    Args:
        description: MiMo 对图片的描述（如"不锈钢弯头"）
        specs: 规格列表（如 ["DN20", "4分"]）
    """
    # 1. jieba 分词提取关键实体词
    # 2. 优先组合完整搜索
    # 3. 拆词降级搜索
    # 4. 返回 Top-5 + 货架位置
    ...
```

#### 第3步: 更新 Agent Prompt 规则（1天）

在 SOUL.md 或 AGENTS.md 中添加图片搜索规则：

```markdown
## 图片搜索规则（新增）
1. 收到图片时，先用 mimo-v2.5 识别图片中的五金件
2. 关注: 品名、规格（DN/D/M）、材质（不锈钢/镀锌/PVC）、颜色、特征
3. 识别后调用 search_by_image 或 search_products 搜索库存
4. 如果规格不确定，用 search_by_image 传入多个可能规格
5. 实在认不出就说"这图有点糊，我看看大概是XX，你确认下"
```

#### 第4步: Agent 回复格式优化（1天）

```markdown
图片搜索结果回复格式：
"兄弟，看这图应该是 [品名] [规格]：
● [品名] [规格] | 库存:[数量] | ¥[价格] | 货架:[位置]
[老王提醒：连带推荐]

如果不对，再发张清楚的照片或告诉我具体型号。"
```

#### 第5步: 测试与调优（3天）

测试场景覆盖:

| 场景 | 测试用例 | 预期 |
|------|---------|------|
| 清晰产品照 | 不锈钢弯头 DN20 正面照 | 正确识别品名+规格 |
| 包装盒 | 生料带包装盒 | OCR 读取产品名 |
| 模糊照片 | 暗光环境下的管件 | 识别大类"弯头"，规格模糊 |
| 复杂场景 | 工具箱内多种工具混放 | 识别主要物品 |
| 相似品区分 | DN15 vs DN20 弯头并排 | 能对比区分 |
| 带文字提问 | 发图+"这多大尺寸" | 根据模型知识和图片回答 |

---

## 5. 集成到现有 MCP Server

### 5.1 新增工具: `search_by_image`

**文件**: `mcp_server.py` 新增约 60 行

```python
# ─── 图片搜索工具 ──────────────────────────────────────────────

@mcp.tool(description="""根据图片识别的结构化描述搜索商品。
调用前需先用 MiMo 多模态模型(mimo-v2.5)识别图片内容。
参数说明:
- description: MiMo 对商品图片的描述，如'不锈钢弯头''PVC管'
- specs: 规格列表，如 ['DN20', '4分']，可选
- category_hint: 品类提示，如'管件'，可选
""")
def search_by_image(description: str, specs: list[str] = None, category_hint: str = "") -> dict:
    """Multi-strategy image search: structured description → keyword extraction → combination search."""
    try:
        import jieba
    except ImportError:
        return _err("jieba not available")
    
    db = get_db()
    desc = _normalize_keyword(description.strip())
    if not desc:
        return _err("描述不能为空")
    
    # 1. jieba 分词提取关键词
    words = [w.strip() for w in jieba.lcut(desc) if len(w.strip()) >= 2]
    all_specs = list(set(specs or []))
    
    # 2. 构建搜索策略列表 (优先级从高到低)
    strategies = []
    
    # 策略1: 完整描述 + 规格
    for spec in all_specs:
        strategies.append(f"{desc} {spec}")
    
    # 策略2: 完整描述单独
    strategies.append(desc)
    
    # 策略3: jieba 提取的关键词 + 规格
    for word in words:
        for spec in all_specs:
            strategies.append(f"{word} {spec}")
    
    # 策略4: 单个关键词
    for word in words:
        strategies.append(word)
    
    # 3. 去重 + 逐一搜索
    seen_ids = set()
    results = []
    
    for strategy in strategies:
        if len(results) >= 5:
            break
        batch = _search_single(strategy, 5)
        for r in batch:
            if r["id"] not in seen_ids:
                seen_ids.add(r["id"])
                r["_match_strategy"] = strategy
                results.append(r)
    
    # 4. 如果指定了品类，在同品类内扩召回
    if category_hint and len(results) < 3:
        cat_results = _rows(db.execute(
            "SELECT * FROM products WHERE category LIKE ? LIMIT 5",
            (f"%{category_hint}%",)
        ).fetchall())
        for r in cat_results:
            if r["id"] not in seen_ids:
                seen_ids.add(r["id"])
                r["_match_strategy"] = f"category:{category_hint}"
                results.append(r)
    
    # 5. 标注货架位置
    for r in results:
        loc = r.get("location") or "未设置"
        parts = loc.split("-") if loc != "未设置" else []
        if len(parts) == 4:
            r["location_display"] = f"{parts[0]}区-{parts[1]}排-{parts[2]}层-第{parts[3]}格"
        else:
            r["location_display"] = loc
    
    return _ok(results[:10], total=len(results[:10]), description=desc, specs=all_specs)
```

### 5.2 依赖更新

`requirements.txt` 新增:
```
# 已存在
fastmcp>=3.4
jieba>=0.42
pypinyin>=0.49

# Image search 可选依赖（图片转 Base64）
Pillow>=10.0
requests>=2.31
```

实际上 `Pillow` 和 `requests` 通常是预装的。关键依赖只有现有的一套。

### 5.3 配置变更

`openclaw.json` 中需要确保:
1. `xiaomi-token-plan` provider 配置完整
2. `tools.media.image` 配置或主模型切换
3. `qqbot-channel` 插件已启用

### 5.4 与现有工具的协作

```
用户发图
    ↓
Agent 接收图片 (多模态模型直接看到图)
    ↓
Agent 理解 → "DN20 不锈钢弯头"
    ↓
Agent 调用 MCP tools:
  ┌─ search_by_image("不锈钢弯头", specs=["DN20"])  ← 新增
  ├─ search_products("不锈钢弯头 DN20")             ← 已有 7层搜索
  └─ get_product_location("不锈钢弯头 DN20")        ← 已有 货架查询
    ↓
Agent 综合结果 → 回复
```

---

## 6. 延迟预算分析

### 6.1 目标: 图片 → 回复 < 5 秒

| 阶段 | 耗时 | 备注 |
|------|:----:|------|
| QQ 传输 + 图片下载 | 200-500ms | QQ 平台延迟，取决于图片大小 |
| OpenClaw Media Understanding | - | 如果主模型是多模态，跳过此步 |
| Agent 推理 (mimo-v2.5 看图) | 1,000-2,000ms | 模型理解图片内容 |
| Agent 推理 (调⽤工具) | 300-500ms | 工具选择 + 参数生成 |
| MCP 工具执行 (SQLite) | **< 10ms** | SQLite 查询极快 |
| 总耗时 | **1.5-3s** | ✅ 目标内 |

### 6.2 详细分解

```
时间线 (ms):
0        500       1000      1500      2000      2500      3000
├────────┼──────────┼──────────┼──────────┼──────────┼─────────┤
QQ 传输  ↓
        图片下载 ↓
                 Agent 看图 (mimo-v2.5) ↓
                                         工具调用 ↓
                                                  SQLite ↓
                                                        回复组装 ↓
                                                               回复发送
```

### 6.3 瓶颈分析与优化

| 瓶颈 | 影响 | 优化方案 |
|------|------|---------|
| QQ 图片下载 | 200-500ms | 控制图片大小，QQ 自动压缩群图 |
| MiMo 模型看图 | 1,000-2,000ms | 使用 Token Plan 区域节点 (sgp)，降低网络延迟 |
| Agent 推理 | 300-500ms | 简化 prompt，少传历史消息（图片 token 已占额度） |

### 6.4 预算估算

| 消耗项 | 单价 | 每次用量 | 成本/次 |
|--------|:----:|:--------:|:-------:|
| mimo-v2.5 input tokens | ¥0.4/M | ~1,085 (含 1024 图片) | ¥0.00043 |
| mimo-v2.5 output tokens | ¥2/M | ~150 | ¥0.00030 |
| **单次图片搜索成本** | | | **≈ ¥0.00073** |

每 1,000 次图片搜索约 ¥0.73，极低成本。且 Token Plan 已有预付费，无需额外支出。

---

## 7. 容错与降级策略

### 7.1 识别失败的分级降级

```
第1级: MiMo 精确识别品名+规格
  ↓ Agent 用 search_by_image 精确匹配 → 成功 ✅
  
第2级: MiMo 识别出品名但规格模糊
  ↓ Agent 搜索同品名所有规格，询问"是这个吗"
  
第3级: MiMo 只能识别品类（"看着像管件"）
  ↓ Agent 搜索同品类热门商品 + 提示"具体哪种"
  
第4级: 图片太模糊/太暗，模型看不出来
  ↓ Agent 回复："图有点糊，大致看起来像是XX类的，
    能不能再说说具体是啥或者重拍一张清楚点的？"
  
第5级: 模型出错或超时
  ↓ 回退到纯文本模式，让用户输入文字描述
```

### 7.2 Agent Prompt 中的容错规则

在 SOUL.md 或 AGENTS.md 中添加：

```markdown
## 图片搜索容错规则
1. 如果图中商品认不出来 → "这图看不太清，你给说说是什么东西？"
2. 如果规格不确定 → 列出同品名的常见规格
3. 如果多物品混放 → 指出你看到的主要物品
4. 如果图片加载失败 → "图没收到，你打字说说要啥"
5. 如果搜索结果为空 → 降级到品类展示 + 让客户进一步说明
6. 如果找到多个匹配 → "这几个看着都像，你看看是哪个？"
```

### 7.3 系统级容错

```
Agent 调用 search_by_image
    ↓
MCP Server 返回:
  - success: true + data → 正常回复
  - success: false + error → Agent 回复"没找到对应商品"
    ↓
Agent 应该:
  1. 检查返回的 sucess 字段
  2. 如果 data 为空 → "图片里的商品库存里没找到，你确认下名称？"
  3. 如果 error → "系统出了点小问题，你打字告诉我吧"
```

---

## 8. 可行性评估

### 8.1 核心问题回答

**Q: 能否区分相似规格 (DN15 vs DN20)？**

取决于照片质量。如果有参照物（如卷尺、硬币）能显示尺寸比例，MiMo 可以区分。如果没有参照物，两张弯头照片视觉上几乎一样。

**解决方案**: Agent prompt 中要求客户拍照时放参照物，或在图片搜索时返回所有相近规格让客户确认。

```
Agent: "看着像弯头，DN15和DN20外观差不多，
我这里两个都有：
● 不锈钢弯头 DN15 | 库存:120 | ¥3.0
● 不锈钢弯头 DN20 | 库存:86  | ¥3.5
你确认下是哪个？"
```

**Q: 低质量/暗光/杂乱照片如何处理？**

MiMo 对低质量图片有较好的鲁棒性，能识别大类。具体到规格可能需要降级到第3级策略。

**Q: 能否识别包装盒上的文字？**

MiMo 有 OCR 能力，能读取产品包装上的品名和规格文字。建议客户优先拍包装盒正面的清晰照。

### 8.2 风险与限制

| 风险 | 等级 | 缓解方案 |
|------|:----:|---------|
| 模型误识别 | 中 | Agent 确认机制："是这个吗？" |
| 图片太大超时 | 低 | QQ 群图自动压缩 < 1MB |
| 网络延迟高 | 中 | Token Plan sgp 区域节点 |
| 多图token消耗 | 低 | 单次最多 1-2 张图 |
| 无实物照片匹配 | 中 | 只用文字描述搜索（降级方案） |

### 8.3 不可行的功能

以下功能 **不推荐** 在当前版本实现：

1. **精确图片匹配**（拍照识别具体品牌型号）
   - 原因：五金件外观相似度极高，且无标准图片库
   - 替代：MiMo 识别 + 文字搜索

2. **图片向量检索**（用图搜图）
   - 原因：需要海量产品实拍图和向量数据库
   - 替代：MiMo 描述 → 关键词搜索

3. **实时视频识别**
   - 原因：超出 QQ Bot 能力范围，延迟过高
   - 替代：截图发送

### 8.4 成功标准

| 指标 | 目标 |
|------|------|
| 图片识别准确率（品名） | ≥ 85% |
| 图片识别准确率（规格） | ≥ 70% |
| 从发图到回复延迟 | < 5s |
| 用户满意度 | 识别正确 + 推荐有用 |

---

## 附录 A: 关键文件位置

| 文件 | 路径 |
|------|------|
| MCP Server | `/root/.openclaw/workspace/laowang3/src/mcp_server.py` |
| OpenClaw 配置 | `/root/.openclaw/openclaw.json` |
| QQ Bot Agent 配置 | `/root/.openclaw/agents/qqbot/workspace/` |
| Agent SOUL 规则 | `/root/.openclaw/agents/qqbot/workspace/SOUL.md` |
| QQ Bot 图片缓存 | `/root/.openclaw/media/qqbot/downloads/` |
| QQ Bot Channel 文档 | `.../node_modules/openclaw/docs/channels/qqbot.md` |
| MiMo Provider 文档 | `.../node_modules/openclaw/docs/providers/xiaomi.md` |
| Media Understanding 文档 | `.../node_modules/openclaw/docs/nodes/media-understanding.md` |
| 数据库 | `/root/.openclaw/workspace/laowang3/data/wujin.db` |
| 知识库 | `/root/.openclaw/agents/qqbot/workspace/knowledge/` |

## 附录 B: MiMo API 测试命令

```bash
# 使用 Token Plan 的 Base URL + API Key 测试图片理解
# (API Key 从 OpenClaw credentials store 获取)
curl -X POST 'https://token-plan-sgp.xiaomimimo.com/v1/chat/completions' \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer <YOUR_TP_API_KEY>' \
  -d '{
    "model": "mimo-v2.5",
    "messages": [
      {
        "role": "user",
        "content": [
          {
            "type": "image_url",
            "image_url": {"url": "<图片URL或Base64>"}
          },
          {
            "type": "text",
            "text": "这是一个五金件，请给出：1.品名 2.材质 3.可能的规格"
          }
        ]
      }
    ],
    "max_completion_tokens": 512
  }'
```

## 附录 C: 数据库 Schema (products 表)

```sql
CREATE TABLE products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    barcode TEXT,
    name TEXT NOT NULL,
    spec TEXT,
    unit TEXT,
    category TEXT,
    brand TEXT,
    cost_price REAL,
    sell_price REAL,
    stock_qty INTEGER DEFAULT 0,
    warehouse TEXT,
    updated_at TEXT,
    pinyin TEXT,
    initials TEXT,
    location TEXT             -- 格式: "A-1-2-3" = 区-排-层-格
);

-- FTS5 全文索引
CREATE VIRTUAL TABLE products_fts USING fts5(
    name, spec, description, category, brand,
    content='products',
    content_rowid='id'
);
```
