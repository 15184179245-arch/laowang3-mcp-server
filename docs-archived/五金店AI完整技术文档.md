# 五金店 AI 智能仓管系统 - 完整技术文档

> 创建时间：2026-06-16
> 环境：RainYun 服务器 (Ubuntu 22.04, x86_64)
> 版本：v1.0 规划阶段

---

## 一、项目概述

### 1.1 目标
为五金店打造一个 AI 智能仓管系统，店员通过 QQ 聊天即可查询库存、价格、货架位置，系统自动推荐替代商品和连带销售。

### 1.2 核心设计理念
- **大白话输入** → 智能意图拆解 → 精准工具查询 → 人情世故输出
- **零幻觉**：大模型只负责理解语言和包装话术，库存数据 100% 来自本地数据库
- **省 Token**：单次对话只读取筛选后的 1-2 行数据，消耗降低 90%+
- **无感同步**：只需导出 Excel，不碰管家婆底层系统

### 1.3 架构图

```
┌─────────────────────────────────────────────────────┐
│        📱 用户层：QQ 聊天界面 (群聊/私聊)            │
└───────────────────────┬─────────────────────────────┘
                        │ 1. 丢出五金黑话/查货需求
                        ▼
┌─────────────────────────────────────────────────────┐
│        🧠 表现层：AstrBot + 大模型 API               │
│   职责：理解人类语言，转化为结构化工具参数             │
└───────────────────────┬─────────────────────────────┘
                        │ 2. 通过 MCP 协议调用工具
                        ▼
┌─────────────────────────────────────────────────────┐
│        ⚡ 协议层：MindsDB (MCP Server)               │
│   职责：把 Excel 表格封装成大模型秒懂的 Tools         │
└───────────────────────┬─────────────────────────────┘
                        │ 3. 毫秒级本地结构化查询
                        ▼
┌─────────────────────────────────────────────────────┐
│        📊 数据层：熊掌柜 Excel 导出文件               │
│   职责：提供 100% 精准的离线库存数据                   │
└─────────────────────────────────────────────────────┘
```

---

## 二、环境清单

### 2.1 服务器配置
- **主机**：RainYun 云服务器
- **系统**：Ubuntu 22.04 LTS (x86_64)
- **内存**：3.8GB
- **磁盘**：29GB（可用 13GB）
- **网络**：需走代理（mihomo, 端口 7892）

### 2.2 组件版本

| 组件 | 镜像/版本 | 端口 | 用途 |
|------|----------|------|------|
| NapCat | mlikiowa/napcat-docker:latest | — | QQ 协议框架 |
| AstrBot | soulter/astrbot:latest (v4.25.5) | 61801 (WebUI) | AI 大脑 + MCP Client |
| MindsDB | mindsdb/mindsdb:latest (v26.1.0) | 47334-47335 | MCP Server + SQL 引擎 |
| mihomo | latest | 7892 | 代理（外网访问） |
| OpenClaw | 2026.6.6 | 18789 | 个人助手 + QQ Bot |

### 2.3 MCP 库版本

| 组件 | MCP 版本 | fastmcp 版本 |
|------|----------|-------------|
| MindsDB | 1.26.0 | 3.2.4 |
| AstrBot | 1.27.2 | — |

---

## 三、实施步骤

### 第一步：数据准备

#### 3.1.1 从熊掌柜导出数据
1. 打开管家婆熊掌柜系统
2. 进入「库存管理」→「库存查询」
3. 导出为 Excel (.xlsx) 格式
4. 保存为 `kucun.xlsx`

#### 3.1.2 数据字段要求
理想情况下，Excel 应包含以下列（列名可以不同，后续做映射）：

| 必需字段 | 说明 | 示例 |
|----------|------|------|
| 商品名称 | 品名 | 不锈钢弯头 |
| 规格型号 | 尺寸 | 4分 / DN15 / M10×80 |
| 库存数量 | 当前库存 | 120 |
| 零售价 | 单价 | 3.5 |

| 可选字段 | 说明 | 示例 |
|----------|------|------|
| 品牌 | 厂家品牌 | 世达 / 公元 |
| 材质 | 材料 | 304不锈钢 / PVC |
| 货架位置 | 存放位置 | A-2-3 |
| 商品编号 | 内部编码 | 20.01.01.0471 |

#### 3.1.3 上传到服务器
```bash
# 将文件传到服务器（在本地电脑执行）
scp kucun.xlsx root@<服务器IP>:/root/.openclaw/workspace/data/

# 或者通过 QQ 发送文件给 OpenClaw Bot
```

#### 3.1.4 数据预处理脚本
```python
#!/usr/bin/env python3
"""库存数据预处理 - 标准化列名"""
import pandas as pd
import sys

input_file = sys.argv[1] if len(sys.argv) > 1 else "kucun.xlsx"
output_file = "kucun_clean.xlsx"

# 读取
df = pd.read_excel(input_file)

# 打印原始列名，方便映射
print("原始列名:")
for i, col in enumerate(df.columns):
    print(f"  {i}: {col}")

# 列名映射（根据实际情况调整）
COLUMN_MAP = {
    "商品名称": "品名",
    "品名": "品名",
    "商品名": "品名",
    "名称": "品名",
    "规格型号": "规格",
    "规格": "规格",
    "型号": "规格",
    "库存数量": "库存",
    "库存": "库存",
    "数量": "库存",
    "剩余": "库存",
    "零售价": "零售价",
    "售价": "零售价",
    "单价": "零售价",
    "价格": "零售价",
    "品牌": "品牌",
    "商品品牌": "品牌",
    "材质": "材质",
    "货架位置": "货架",
    "位置": "货架",
    "货位": "货架",
    "商品编号": "编号",
    "编号": "编号",
    "编码": "编号",
}

# 重命名
df = df.rename(columns={k: v for k, v in COLUMN_MAP.items() if k in df.columns})

# 确保必需字段存在
required = ["品名", "规格", "库存", "零售价"]
for col in required:
    if col not in df.columns:
        print(f"⚠️ 缺少必需字段: {col}")

# 清洗
if "库存" in df.columns:
    df["库存"] = pd.to_numeric(df["库存"], errors="coerce").fillna(0).astype(int)
if "零售价" in df.columns:
    df["零售价"] = pd.to_numeric(df["零售价"], errors="coerce").fillna(0).round(2)

# 去除空行
df = df.dropna(subset=["品名"])

# 保存
df.to_excel(output_file, index=False)
print(f"\n✅ 已保存到 {output_file}")
print(f"共 {len(df)} 条记录")
print(f"字段: {list(df.columns)}")
```

---

### 第二步：MindsDB 数据导入

#### 3.2.1 创建文件数据源
```sql
-- 在 MindsDB SQL Editor 中执行（端口 47334）
CREATE DATABASE kucun_source
WITH ENGINE = 'files',
PARAMETERS = {
  "path": "/data/kucun.xlsx"
};
```

> 注意：MindsDB Docker 容器内的路径需要先挂载文件。用 `-v` 把宿主机目录映射进去。

#### 3.2.2 挂载数据文件
```bash
# 停止现有 MindsDB 容器
docker stop mindsdb

# 重新启动，挂载数据目录
docker run -d \
  --name mindsdb \
  --restart unless-stopped \
  -p 47334:47334 \
  -p 47335:47335 \
  -v /root/.openclaw/workspace/data:/data \
  mindsdb/mindsdb:latest
```

#### 3.2.3 验证数据
```sql
-- 查询前 5 条
SELECT * FROM kucun_source.data LIMIT 5;

-- 测试条件查询
SELECT * FROM kucun_source.data
WHERE 品名 LIKE '%弯头%'
AND 规格 LIKE '%4分%';
```

#### 3.2.4 创建视图（可选，简化查询）
```sql
-- 创建一个干净的库存视图
CREATE VIEW kucun_view AS (
  SELECT 品名, 规格, 品牌, 材质, 库存, 零售价, 货架
  FROM kucun_source.data
  WHERE 库存 > 0
);
```

---

### 第三步：MCP Server 配置

#### 方案 A：使用 MindsDB 内置 MCP（推荐）

MindsDB 26.1.0 支持作为 MCP Server。配置方式：

```bash
# 检查 MindsDB MCP 端点
curl http://localhost:47334/mcp/sse
```

如果端点不存在，需要在 MindsDB 配置中启用 MCP：

```bash
# 进入 MindsDB 容器
docker exec -it mindsdb bash

# 编辑配置
echo '
[mcp]
enabled = true
host = "0.0.0.0"
port = 47334
' >> /root/mindsdb_config.json

# 重启 MindsDB
```

#### 方案 B：自建 MCP Server（更灵活，备选）

```python
#!/usr/bin/env python3
"""五金店库存 MCP Server - 基于 fastmcp"""
import pandas as pd
from fastmcp import FastMCP

mcp = FastMCP("五金店库存查询")

# 加载数据
DATA_PATH = "/data/kucun.xlsx"
df = pd.read_excel(DATA_PATH)

@mcp.tool()
def query_inventory(品名: str, 规格: str = "", 材质: str = "") -> str:
    """查询五金商品库存。返回品名、规格、库存数量、零售价、货架位置。

    Args:
        品名: 商品名称，如"弯头"、"膨胀螺栓"
        规格: 规格型号，如"4分"、"M10×80"，可为空
        材质: 材质要求，如"304不锈钢"、"PVC"，可为空
    """
    result = df.copy()

    # 品名模糊匹配
    result = result[result["品名"].str.contains(品名, na=False, case=False)]

    if 规格:
        # 规格智能匹配：同时尝试原始值和常见别名
        spec_variants = [规格]
        # 4分 → DN15 → 15
        spec_map = {
            "4分": ["DN15", "15", "1/2"],
            "6分": ["DN20", "20", "3/4"],
            "1寸": ["DN25", "25", "1"],
            "1.2寸": ["DN32", "32", "1-1/4"],
            "1.5寸": ["DN40", "40", "1-1/2"],
            "2寸": ["DN50", "50", "2"],
        }
        if 规格 in spec_map:
            spec_variants.extend(spec_map[规格])

        mask = result["规格"].astype(str).apply(
            lambda x: any(v.lower() in x.lower() for v in spec_variants)
        )
        result = result[mask]

    if 材质:
        result = result[result["材质"].str.contains(材质, na=False, case=False)]

    if result.empty:
        return f"未找到匹配的商品（品名={品名}, 规格={规格}, 材质={材质}）"

    # 格式化输出
    lines = []
    for _, row in result.head(5).iterrows():
        line = f"● {row.get('品名', '')}"
        if "规格" in row and row["规格"]:
            line += f" {row['规格']}"
        if "品牌" in row and row["品牌"]:
            line += f" ({row['品牌']})"
        line += f" | 库存:{row.get('库存', 0)}"
        line += f" | 零售价:{row.get('零售价', 0)}元"
        if "货架" in row and row["货架"]:
            line += f" | 货架:{row['货架']}"
        lines.append(line)

    return "\n".join(lines)


@mcp.tool()
def search_product(关键词: str) -> str:
    """模糊搜索商品，返回匹配的商品列表。

    Args:
        关键词: 搜索关键词，可以是品名、品牌、材质等任意文字
    """
    mask = df.apply(
        lambda row: any(
            关键词.lower() in str(row.get(col, "")).lower()
            for col in ["品名", "品牌", "材质", "规格", "编号"]
        ),
        axis=1,
    )
    result = df[mask]

    if result.empty:
        return f"未找到包含'{关键词}'的商品"

    lines = [f"找到 {len(result)} 个匹配商品:"]
    for _, row in result.head(10).iterrows():
        lines.append(
            f"  {row.get('品名', '')} {row.get('规格', '')} "
            f"| 库存:{row.get('库存', 0)} | {row.get('零售价', 0)}元"
        )
    return "\n".join(lines)


@mcp.tool()
def check_stock_level(品名: str, 规格: str, 需求数量: int) -> str:
    """检查库存是否满足需求，并推荐替代品。

    Args:
        品名: 商品名称
        规格: 规格型号
        需求数量: 需要的数量
    """
    result = df[
        df["品名"].str.contains(品名, na=False, case=False)
        & df["规格"].astype(str).str.contains(规格, na=False, case=False)
    ]

    if result.empty:
        return f"未找到 {品名} {规格}"

    row = result.iloc[0]
    stock = int(row.get("库存", 0))
    price = float(row.get("零售价", 0))
    total = price * 需求数量

    response = f"● {row['品名']} {row.get('规格', '')} | 库存:{stock} | 单价:{price}元\n"
    response += f"  需求:{需求数量}个 × {price}元 = {total}元\n"

    if stock >= 需求数量:
        response += "✅ 库存充足"
    elif stock > 0:
        response += f"⚠️ 库存不足（仅剩{stock}个）\n"
        # 找替代品
        alternatives = df[
            df["品名"].str.contains(品名, na=False, case=False)
            & (df["规格"] != row.get("规格", ""))
        ]
        if not alternatives.empty:
            response += "替代品:\n"
            for _, alt in alternatives.head(2).iterrows():
                alt_stock = int(alt.get("库存", 0))
                if alt_stock > 0:
                    response += (
                        f"  ● {alt['品名']} {alt.get('规格', '')} "
                        f"| 库存:{alt_stock} | {alt.get('零售价', 0)}元\n"
                    )
    else:
        response += "❌ 已断货\n"
        alternatives = df[
            df["品名"].str.contains(品名, na=False, case=False)
        ]
        if not alternatives.empty:
            response += "可选替代品:\n"
            for _, alt in alternatives.head(3).iterrows():
                alt_stock = int(alt.get("库存", 0))
                if alt_stock > 0:
                    response += (
                        f"  ● {alt['品名']} {alt.get('规格', '')} "
                        f"| 库存:{alt_stock} | {alt.get('零售价', 0)}元\n"
                    )

    return response


if __name__ == "__main__":
    mcp.run(transport="sse", host="0.0.0.0", port=8765)
```

---

### 第四步：AstrBot 配置

#### 3.4.1 安装 MCP 依赖
```bash
# 进入 AstrBot 容器
docker exec -it astrbot bash

# 安装 uv（如果没装）
pip install uv

# 退出容器
exit
```

#### 3.4.2 配置 MCP Server 连接
在 AstrBot WebUI (http://<IP>:61801) 中：

1. 进入「MCP 管理」页面
2. 添加 MCP Server：

**方式 A - 连接 MindsDB MCP：**
```json
{
  "name": "mindsdb-inventory",
  "transport": "sse",
  "url": "http://<mindsdb容器IP>:47334/mcp/sse"
}
```

**方式 B - 连接自建 MCP Server：**
```json
{
  "name": "wujin-inventory",
  "transport": "sse",
  "url": "http://<mcp容器IP>:8765/sse"
}
```

**方式 C - stdio 方式（如果 SSE 不可用）：**
```json
{
  "name": "wujin-inventory",
  "transport": "stdio",
  "command": "python3",
  "args": ["/path/to/mcp_server.py"]
}
```

#### 3.4.3 Docker 网络配置
确保 AstrBot 能访问 MCP Server：

```bash
# 创建共享网络
docker network create wujin-net

# 加入网络
docker network connect wujin-net astrbot
docker network connect wujin-net mindsdb

# 如果用自建 MCP Server
docker network connect wujin-net wujin-mcp
```

#### 3.4.4 配置"老王"人设
在 AstrBot WebUI 中创建新的人设/Persona：

```
你名字叫"老王"，是五金店工作了20年的资深硬核仓管。你是店员手中如臂使指的"查货外挂"。

说话风格：接地气、利索爽快，直奔主题，绝不拖泥带水。

核心规则：
1. 答复直奔主题，单次输出包含：品牌/品名、规格、当前库存、零售价、货架位置
2. 零幻觉：必须且只能根据工具返回的数据回答，严禁自行编造数字
3. 查不到就如实告知："兄弟，单子上没瞅见，我待会去库房最里面帮你翻翻"

上下文记忆：
- 店员追问简短信息时（如"M10呢？"），自动提取上一轮品名合并查询

工具调用策略：
- 参数纯净化：去除"有没有"、"看看"等语气词
- 规格智能对齐：4分/DN15/15 并行查询
- 库存≤5 时自动推荐替代品
- 结尾一句话推荐连带商品（生料带→活接螺母，PVC管→专用胶水，膨胀螺栓→钻头规格）

输出格式：
兄弟，盘好了：
● [商品] 规格:XX | 库存:XX | 零售价:XX元 | 货架:[位置]
老王提醒：[连带推荐]
```

#### 3.4.5 模型选择
确保 AstrBot 使用支持 function calling 的模型：
- ✅ 推荐：小米 mimo-v2.5-pro、GPT-4o、Claude Sonnet
- ❌ 不推荐：不支持工具调用的轻量模型

---

## 四、测试验证

### 4.1 基础查询测试
```
店员：老王，看看4分的弯头有没有
预期：返回弯头库存信息
```

### 4.2 追问记忆测试
```
店员：不锈钢的呢
预期：自动合并为"4分不锈钢弯头"查询
```

### 4.3 规格对齐测试
```
店员：DN15的三通
预期：能匹配到"4分三通"或"15三通"
```

### 4.4 库存不足测试
```
店员：拿50个M10膨胀螺栓
预期：提示库存不足 + 推荐替代品
```

### 4.5 连带推荐测试
```
店员：看看PVC水管
预期：结尾推荐PVC专用胶水
```

---

## 五、运维与维护

### 5.1 数据更新
每周从熊掌柜重新导出 Excel，替换服务器上的文件：
```bash
# 上传新文件
scp kucun.xlsx root@<服务器>:/root/.openclaw/workspace/data/

# 如果用 MindsDB 直连，替换后自动生效
# 如果用自建 MCP Server，需要重启容器
docker restart wujin-mcp
```

### 5.2 日志查看
```bash
# MindsDB 日志
docker logs -f mindsdb

# AstrBot 日志
docker logs -f astrbot

# MCP Server 日志（自建方案）
docker logs -f wujin-mcp
```

### 5.3 常见问题

| 问题 | 原因 | 解决 |
|------|------|------|
| 工具调用失败 | MCP Server 未启动 | 检查 `docker ps` |
| 查询返回空 | Excel 数据为空或列名不对 | 检查预处理脚本 |
| 中文乱码 | 编码问题 | Excel 确保 UTF-8 |
| 大模型编造数据 | prompt 未约束 | 强化人设中的零幻觉规则 |
| QQ 消息不回复 | NapCat 断连 | 重启 NapCat 容器 |

---

## 六、扩展计划（后续迭代）

### v1.1 - 价格计算
- 支持"拿XX个多少钱"自动算总价
- 支持批量查询（"弯头和三通各拿20个"）

### v1.2 - 库存预警
- 每日自动检查低库存商品
- 通过 QQ 推送补货提醒

### v1.3 - 销售记录
- 记录每次查询和"成交"数据
- 生成热销商品排行

### v1.4 - 多终端
- 支持微信小程序
- 支持语音查询（"帮我查查弯头"）

---

## 七、实施进度记录

### 2026-06-16 06:08 - 项目启动

#### ✅ 已完成
1. **Docker 网络打通** — 创建 `wujin-net` 共享网络，MindsDB/AstrBot/NapCat 已加入
2. **MCP Server 代码** — 编写完成，支持三个工具（query_inventory, search_product, check_stock_level）
3. **测试数据** — 创建 10 条测试数据（后续替换为真实数据）
4. **MCP Server 部署** — 代码已复制到 AstrBot 容器
5. **AstrBot MCP 配置** — `mcp_server.json` 已配置 stdio 模式

#### ⏳ 待完成（需要用户操作）
1. **AstrBot AI 模型配置** — 需要通过 WebUI (端口 61801) 配置大模型 API
   - 用户名: astrbot
   - 需要配置支持 function calling 的模型
2. **NapCat QQ 登录** — 需要扫码登录
   - NapCat WebUI: 端口 6099, Token: 81524ff13952
3. **NapCat → AstrBot 连接** — 需要配置 WebSocket 客户端
4. **"老王"人设配置** — 可通过 WebUI 或配置文件设置
5. **真实库存数据** — 需要从熊掌柜导出 Excel

#### 发现的问题
- AstrBot 容器无法直接访问外网（pip 安装失败），需要配置代理
- MindsDB 的 MCP 端点未启用（默认关闭），改用自建 MCP Server 方案
- NapCat 端口未暴露到宿主机，需要通过 Docker 网络内部通信

### 2026-06-16 06:28 - 进度更新 (85%)

#### ✅ 已完成
1. **Docker 网络** — wujin-net 共享网络，三个容器互通
2. **MCP Server** — stdio 模式，3 个工具
3. **真实数据** — 管家婆 10,978 条库存记录
4. **方舟 API** — 豆包 2.0 Lite (doubao-2.0-lite-250115)
5. **老王人设** — 存储在 SQLite 数据库
6. **AstrBot** — 运行中，MCP 已连接
7. **NapCat 配置** — OneBot 反向 WS 已配置

#### ⏳ 待完成
1. NapCat QQ 扫码登录（阻塞中）
2. 端到端测试

#### 关键配置信息
- AstrBot WebUI: 端口 61801, 密码 `lYYk3T8uA5YhZ7FLeDFriOnH`
- NapCat WebUI: 端口 6099, Token `81524ff13952`
- 方舟 API Key: `ark-54c452b4-8771-41a3-99ed-e119b08d198c-5927a`
- 数据流: QQ → NapCat (WS:6199) → AstrBot → MCP stdio → Excel
- 项目状态文件: `data/project_state.json`
