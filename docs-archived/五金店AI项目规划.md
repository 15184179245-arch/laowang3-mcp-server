# 五金店 AI 智能仓管系统 - 项目规划

## 📊 环境调研结果

### 组件版本与兼容性

| 组件 | 版本 | MCP 支持 | 状态 |
|------|------|----------|------|
| MindsDB | v26.1.0 | ✅ MCP 1.26.0 + fastmcp 3.2.4 | 运行中 |
| AstrBot | v4.25.5 | ✅ MCP 1.27.2 | 运行中 |
| NapCat | latest | N/A（消息通道） | 运行中 |
| Python | 3.x | ✅ | AstrBot 容器内 |
| Node.js | 22+ | ✅ | AstrBot 容器内 |
| uv | ✅ | ✅ | AstrBot 容器内 |

**结论：所有组件均已就绪，MCP 协议版本兼容，可以直接对接。**

---

## 🏗️ 架构实现方案

### 数据流

```
用户 QQ 消息
    ↓
NapCat (OneBot v11 WebSocket)
    ↓
AstrBot (AI 大脑 + 人设 + MCP Client)
    ↓ MCP 协议调用
MindsDB (MCP Server + SQL 查询引擎)
    ↓
本地 Excel/CSV (熊掌柜库存数据)
```

### 四步实施计划

#### 第一步：数据导入（预计 30 分钟）

**目标：** 将熊掌柜导出的 Excel 导入 MindsDB

**方法：**
1. 用户提供 `kucun.xlsx` 文件
2. 上传到服务器 `/root/.openclaw/workspace/data/`
3. 通过 MindsDB API 创建文件数据源：
   ```sql
   CREATE DATABASE kucun_source
   WITH ENGINE = 'files',
   PARAMETERS = {
     "path": "/root/.openclaw/workspace/data/kucun.xlsx"
   };
   ```
4. 验证数据可查询：
   ```sql
   SELECT * FROM kucun_source.data LIMIT 5;
   ```

**注意事项：**
- Excel 列名需要标准化（品名、规格、材质、库存、零售价、货架位置）
- 中文编码需要确认 UTF-8
- 数据量预估：五金店通常 2000-5000 SKU，完全在 MindsDB 能力范围内

#### 第二步：MindsDB MCP Server 配置（预计 20 分钟）

**目标：** 让 MindsDB 暴露 MCP 工具接口

**方法：**
MindsDB 26.1.0 内置 MCP Server 支持。需要：

1. 启用 MindsDB 的 MCP 端点（默认可能未开启）
2. 配置 MCP 工具定义：
   - `query_inventory(品名, 规格, 材质)` → 查询库存
   - `search_product(关键词)` → 模糊搜索商品
   - `get_price(品名, 规格)` → 查询价格
   - `check_stock_level(品名, 规格, 数量)` → 检查库存是否充足

3. 每个工具对应一条 SQL 查询模板，MindsDB 自动封装为 MCP Tool

**备选方案：**
如果 MindsDB 的 MCP Server 配置复杂，可以自建一个轻量 MCP Server：
- 用 Python + fastmcp 库（AstrBot 容器内已有）
- 直接读 Excel 文件 + 暴露 MCP 工具
- 更灵活，完全掌控工具定义

#### 第三步：AstrBot MCP Client 对接（预计 20 分钟）

**目标：** 让 AstrBot 能调用 MindsDB 的 MCP 工具

**方法：**
1. AstrBot v4.25.5 原生支持 MCP Client
2. 在 AstrBot WebUI (端口 61801) 中添加 MCP Server 配置：
   ```json
   {
     "name": "mindsdb-inventory",
     "transport": "sse",
     "url": "http://mindsdb:47334/mcp/sse"
   }
   ```
   或者用 stdio 方式：
   ```json
   {
     "name": "mindsdb-inventory",
     "transport": "stdio",
     "command": "python3",
     "args": ["/path/to/mcp_server.py"]
   }
   ```

3. 验证 AstrBot 能看到工具列表

#### 第四步：人设与提示词配置（预计 15 分钟）

**目标：** 加载"老王"人设，配置工具调用策略

**方法：**
1. 在 AstrBot 中创建"老王"人设
2. 导入笔记中的完整人设提示词
3. 配置工具调用规则：
   - 参数纯净化（去除语气词）
   - 规格智能对齐（4分/DN15/15 并行查询）
   - 水位智能推荐（库存≤5 时推荐替代品）
   - 连带推荐（生料带→活接螺母）

---

## ⚠️ 风险与对策

| 风险 | 影响 | 对策 |
|------|------|------|
| Excel 格式不标准 | 导入失败 | 提前获取样本，预处理脚本 |
| MindsDB MCP 端点未开放 | 对接失败 | 自建 MCP Server 备选方案 |
| AstrBot MCP 配置差异 | 工具不可用 | 参考官方文档 v4.25.5 |
| 中文编码问题 | 查询乱码 | 强制 UTF-8 转码 |
| 大模型幻觉 | 数据不准 | 严格约束：只用工具返回数据 |
| 代理网络延迟 | 响应慢 | MindsDB 本地查询，无网络依赖 |

---

## 📋 前置条件（需要用户提供）

1. **库存数据文件** — 熊掌柜导出的 Excel (.xlsx 或 .xls)
   - 最好包含：商品名、规格、品牌/材质、库存数量、零售价、货架位置
   - 如果列名不标准，我来写预处理脚本

2. **AstrBot WebUI 访问** — 端口 61801，需要知道登录密码
   - 或者告诉我当前配置，我通过 API/文件直接改

3. **确认大模型选择** — AstrBot 当前用的什么模型？
   - 推荐：支持 function calling 的模型（如小米 mimo-v2.5-pro）
   - 不推荐：不支持工具调用的模型

---

## 🎯 预期效果

完成后的使用场景：

```
店员：老王，看看接4分管的不锈钢弯头还有没有

老王：兄弟，盘好了：
● 304不锈钢弯头 4分 | 库存:120个 | 零售价:3.5元 | 货架:A-2-3

老王提醒：顺带拿【活接螺母】和【生料带】，安装必备
```

```
店员：拿20个多少钱

老王：20个 × 3.5元 = 70元，库存充足，直接拿就行。
```

```
店员：M10的膨胀螺栓呢

老王：兄弟，盘好了：
● 国标膨胀螺栓 M10×80 | 库存:3个 | 零售价:1.2元 | 货架:C-1-5
● 德力西膨胀螺栓 M10×80 | 库存:45个 | 零售价:1.5元 | 货架:C-1-6 (备选)

老王提醒：M10配14钻头，别拿错了
```
