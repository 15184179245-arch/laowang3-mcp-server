# 老王3.0 - 五金店AI店员助手 产品需求文档

## 1. 产品定位

**老王AI店员助手** 是一款专为五金店打造的智能助手，帮助店员快速完成商品查询、报价、库存检查、连带销售推荐和知识问答等日常操作，减少出错率，提升销售效率。

## 2. 目标用户

- 五金店店员（主要）
- 五金店店长/老板
- 收银/库管人员

## 3. 技术栈

| 组件 | 技术选型 | 版本要求 |
|------|----------|----------|
| 运行时 | Python | >= 3.10 |
| 数据库 | SQLite | >= 3.37 |
| 协议 | MCP (Model Context Protocol) | - |
| 框架 | FastMCP | >= 3.4, < 4 |
| 分词 | jieba | >= 0.42 |
| 拼音 | pypinyin | >= 0.49 |
| 终端 | QQ / 微信 Bot | - |

## 4. 核心功能

### 4.1 商品搜索
- **精确搜索**：按条形码、品名精确匹配
- **模糊搜索**：按品名、规格关键词模糊匹配
- **泛化搜索**：意图展开，同义词/别名/上位词扩展
- **7层降级链**：严格匹配 → 品名匹配 → 品名+规格 → 分类匹配 → 同音/拼音 → 分词重组 → 兜底推荐
- **响应时间**：< 300ms

### 4.2 报价计算
- 按品名+规格+数量计算总价
- 支持批量报价
- 自动显示库存余量

### 4.3 库存管理
- 实时库存查询
- 安全库存告警（低于阈值标红）
- 缺货替代推荐（同品类/同规格替代品）

### 4.4 连带销售推荐
- 关联商品推荐（买钻头→推荐钻头套装、手套）
- 装修场景打包推荐（水电改造→水管+接头+生料带+阀门）
- 基于知识库的规则引擎

### 4.5 知识问答
- 五金商品知识库检索
- 用法/规格/材质问答
- 装修方案咨询

## 5. 系统架构

```
OpenClaw Agent
    │
    ├── Skills Layer
    │   └── laowang3-hardware (商品查询/推荐 Skill)
    │
    ├── MCP Server (Python + FastMCP)
    │   ├── 商品搜索工具 (query_product, search_products)
    │   ├── 库存检查工具 (check_stock)
    │   ├── 报价计算工具 (calculate_price)
    │   └── ... (共20个 MCP Tools)
    │
    ├── Database Layer (SQLite + wujin.db)
    │
    └── 终端接入 (QQ / 微信 Bot)
```

### MCP Tools 清单（20个）

| # | 工具名 | 功能 | 说明 |
|---|--------|------|------|
| 1 | query_product | 精确/模糊查询商品 | 按条码/品名查找 |
| 2 | search_products | 泛化搜索 | 意图展开+7层降级 |
| 3 | check_stock | 库存检查 | 含替代推荐 |
| 4 | calculate_price | 报价计算 | 数量×售价 |
| 5 | batch_price | 批量报价 | 多商品同时报价 |
| 6 | recommend_cross_sell | 连带销售推荐 | 关联商品 |
| 7 | recommend_scenario | 场景打包推荐 | 装修方案 |
| 8 | suggest_substitute | 缺货替代推荐 | 同功能替代品 |
| 9 | get_product_detail | 商品详情 | 完整信息 |
| 10 | query_by_category | 按分类查询 | 品类浏览 |
| 11 | query_by_brand | 按品牌查询 | 品牌筛选 |
| 12 | check_low_stock | 低库存告警 | 安全库存阈值 |
| 13 | search_knowledge | 知识库检索 | 五金知识问答 |
| 14 | unit_convert | 单位换算 | 寸↔mm↔分 |
| 15 | spec_parse | 规格解析 | 解析自然语言规格 |
| 16 | ping | 服务健康检查 | 连通性测试 |
| 17 | get_scenarios | 获取装修场景列表 | 场景目录 |
| 18 | search_aliases | 别名查询 | 查同义词/别名 |
| 19 | fuzzy_match | 拼音/同音容错 | 纠错匹配 |
| 20 | get_db_stats | 数据库统计 | 商品总数/分类统计 |

## 6. 数据库设计

### products 表

| 字段 | 类型 | 说明 |
|------|------|------|
| barcode | TEXT PRIMARY KEY | 条形码 |
| name | TEXT NOT NULL | 商品名称 |
| spec | TEXT | 规格型号 |
| unit | TEXT | 单位（个/米/包/卷） |
| category | TEXT | 分类 |
| brand | TEXT | 品牌 |
| cost_price | REAL | 进货价 |
| sell_price | REAL | 售价 |
| stock_qty | INTEGER | 库存数量 |
| warehouse | TEXT | 仓库位置 |
| updated_at | TEXT | 更新时间（ISO 8601） |

## 7. 性能要求

| 指标 | 目标 |
|------|------|
| 单次搜索响应 | < 300ms |
| 批量报价响应 | < 500ms |
| 并发支持 | 50 QPS |
| 数据库启动加载 | < 2s |
| 服务可用性 | 99.9% |

## 8. 成本控制

- **零额外费用**：无第三方API调用费，仅消耗模型API调用费
- **本地优先**：搜索、报价、库存均在本地SQLite完成
- **知识库本地化**：无需向量数据库，基于规则匹配+FTS全文检索
