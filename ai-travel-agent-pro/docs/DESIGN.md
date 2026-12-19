# AI Travel Agent 二次开发设计文档（初稿）

> **文档用途**：课程二次开发设计报告 & AI 辅助编程（Trae / Qoder）研发规范（Spec）  
> **开发模式**：单人全栈开发（AI 辅助编码）  
> **技术路线**：FastAPI 后端 + React 18 (TypeScript + Tailwind CSS) 现代前端 + DeepSeek V4.1 Flash (`deepseek-flash`) + SQLite

---

## 1. 项目背景与需求分析

### 1.1 原系统现状与核心痛点

原项目 `ai_travel_agent` 包含云端版（`travel_agent.py`，基于 DeepSeek `deepseek-flash` 与内置 `deepseek_web_search`）和本地版（`local_travel_agent.py`，基于 Agno + Ollama `llama3.2` + SerpAPI），采用 Streamlit 单页表单实现 `Researcher → Planner` 线性行程生成及基础 `.ics` 导出。

通过源码分析，原系统存在以下 4 类明显局限：

| 改进维度 | 原系统现状 | 存在的核心痛点 |
| :--- | :--- | :--- |
| **记忆能力（方向 1）** | 仅通过 `st.session_state.itinerary` 临时缓存单次输出 | 属于典型的“一次性问答”：刷新页面即丢失；无法保存用户长期出行偏好；无法基于已生成行程进行多轮对话局部修改或版本回退。 |
| **反思机制（方向 2）** | 单向线性执行 `Researcher → Planner`，无任何质量校验 | 模型容易出现景点跨区折返、时间排得过满、隐性超预算或遗漏天数等问题，生成即终点，缺少“生成—评估—修正”自我纠错闭环。 |
| **规划质量（方向 4）** | 输入仅含“目的地”和“天数”；输出为无约束自由文本 | 缺少出发日期、预算上限、同行人群、出行节奏等关键约束；纯文本难以精确统计预算或做结构化渲染；未显式约束联网调研覆盖气候、开放时间与避坑信息。 |
| **前端交互与输出（方向 5）** | Streamlit 纵向单列表单，同步阻塞转圈；`.ics` 仅靠正则 `Day (\d+)` 切分 | 界面简陋、等待过程无状态反馈；`.ics` 默认从当天排期、仅支持全天事件且 `dtstart == dtend`（部分日历软件兼容性差），中文格式“第 1 天”会匹配失败。 |

### 1.2 二次开发目标与范围界定

结合单人一周开发周期，本次二次开发以云端版 `travel_agent.py` 为基础进行解耦重构，聚焦 **记忆（1）、反思（2）、规划质量（4）、前端与输出（5）** 四大方向（不额外引入难申请的第三方地图/天气商业 API，改为通过**强化提示词约束 DeepSeek 内置联网搜索**获取当季天气、票价与交通等实时信息）：

1. **规划结构化**：升级多维度输入约束与四维定向联网调研，强制 Planner 输出标准 JSON Schema 行程单作为全系统数据总线。
2. **反思闭环化**：引入“Python 规则硬校验 + Critic Agent 四维软评审”的双层评估节点，自动发现问题并驱动 Planner 定向修正（最多 2 轮）。
3. **记忆双层化**：基于 SQLite 实现**长期记忆**（用户画像偏好自动提取 + 历史行程存档）与**短期记忆**（多轮对话局部修改 + 行程版本栈与一键回退）。
4. **交互产品化**：重构为 **FastAPI + React 三栏现代工作台**，支持 SSE 实时步骤流式展示、逐日时间轴卡片、预算可视化图表、AI 反思修正对比报告，以及基于真实出发日期和具体时段的精准 `.ics` / Markdown / 打印 PDF 导出。

---

## 2. 总体架构与技术选型

### 2.1 技术选型及理由

| 层级 | 选用技术 | 选型理由 |
| :--- | :--- | :--- |
| **后端框架** | Python 3.10+ / FastAPI / Pydantic v2 | 异步原生支持 SSE 流式推送；Pydantic 强校验 LLM 输出的 JSON 结构并自动生成 Swagger 接口文档。 |
| **前端框架** | **React 18 + TypeScript + Vite + Tailwind CSS** | AI 编程工具（Trae / Qoder）对 React + TS + Tailwind 的代码生成准确率最高、JSX 单文件组件结构清晰、样式零冲突，最易快速构建现代感 UI。 |
| **前端组件生态** | `lucide-react`（图标）、`recharts`（图表） | 轻量无冗余，快速实现预算分布饼图/柱状图与精致卡片图标。 |
| **大模型与搜索** | OpenAI SDK + DeepSeek (`deepseek-flash`) + `deepseek_web_search` | 复用原云端版能力，无需额外申请搜索 API，中文长文本与 JSON 指令遵循稳定；同时保留模型配置抽象层以兼容后续切换。 |
| **数据持久化** | SQLite（标准库 `sqlite3` 或 `SQLAlchemy`） | 零部署、单文件本地持久化，单人开发与验收演示极其稳定。 |
| **导出引擎** | `icalendar` + Markdown 模板 + 浏览器 `@media print` | 修复原版 `.ics` 缺陷并支持精准时段日程；轻量输出美观可打印 PDF。 |

### 2.2 系统分层架构图

```mermaid
flowchart TB
    subgraph Frontend["前端工作台 (React 18 + TS + Tailwind)"]
        SB[左侧边栏\n长期偏好管理 & 历史行程库]
        MB[中间主画布\n总览指标 / 时间轴卡片 / 预算图表 / 反思报告]
        CR[右侧微调区\n多轮对话修改 & 版本切换回退]
        ST[SSE 实时进度条\n调研 → 规划 → 评审 → 修正]
    end

    subgraph Backend["后端服务层 (FastAPI)"]
        GW[REST API & SSE 流式网关]
        ORCH[Agent 编排器 Orchestrator]
        EXP[多格式导出服务\n精准时段 ICS / Markdown]
    end

    subgraph Agents["多智能体协作层 (DeepSeek Flash)"]
        AG1[Researcher Agent\n四维定向联网检索]
        AG2[Planner Agent\n结构化生成 & 局部微调]
        AG3[Critic Agent\n规则硬校验 + 四维软评审]
        AG4[Memory Extractor\n对话偏好自动提炼]
    end

    subgraph Storage["持久化存储层 (SQLite)"]
        DB1[(user_profiles\n长期用户画像)]
        DB2[(trips\n历史行程主表)]
        DB3[(itinerary_versions\n版本栈 & 反思日志)]
        DB4[(chat_messages\n短期对话历史)]
    end

    Frontend <-->|REST + SSE| GW
    GW --> ORCH
    GW --> EXP
    ORCH <--> Agents
    ORCH <--> Storage
    GW <--> Storage
```

### 2.3 Agent 生成—评估—修正闭环状态流

```mermaid
flowchart TD
    START([用户提交结构化出行需求]) --> LOAD_MEM[读取 SQLite 用户长期画像]
    LOAD_MEM --> RES[Step 1: Researcher 联网调研\n景点/餐饮/住宿/气候与避坑 + 来源提取]
    RES -->|SSE 推送调研摘要与引用链接| PLAN[Step 2: Planner 生成 JSON 初稿 v1]
    PLAN -->|SSE 推送初稿就绪| RULE[Step 3a: Python 规则硬校验\n天数匹配 / 预算上限 / 每日活动数]
    RULE --> CRITIC[Step 3b: Critic Agent 四维打分评审\n顺路度 / 节奏 / 偏好匹配 / 实用性]
    CRITIC -->|SSE 推送本轮评分与问题清单| CHECK{通过标准?\n硬校验通过 且 均分>=8.0\n或 轮次>=2}
    CHECK -->|否: 回传缺陷清单与修改指令| REVISE[Step 4: Planner 定向修正行程]
    REVISE --> RULE
    CHECK -->|是| PERSIST[落盘 SQLite: 保存最终版与完整反思日志]
    PERSIST -->|SSE 推送 final 事件| DONE([前端渲染看板，进入多轮微调状态])
```

---

## 3. 核心功能模块详细设计

### 3.1 规划质量升级模块（对应方向 4）

1. **结构化需求采集**：
   * 扩展输入字段：`destination`（目的地）、`start_date`（出发日期）、`num_days`（天数，1~14天）、`budget_limit`（总预算，元）、`travelers`（同行类型：独行/情侣/朋友/亲子/带长辈）、`pace`（节奏：特种兵/适中/悠闲）、`interests`（兴趣标签多选）、`special_notes`（补充要求）。
2. **四维定向联网调研（升级 `Researcher`）**：
   * 在系统提示词中强制要求调用 `deepseek_web_search` 覆盖 4 类实用信息：① 核心景点最新开放时间/预约要求/参考票价；② 当地特色餐饮与人均消费区间；③ 交通便利的住宿片区与参考价位；④ 目标出发月份的气候特征、穿搭建议及常见避坑提示。
   * 复用并优化 `extract_sources` 提取所有联网引用来源，在前端「调研来源」折叠面板中透明展示，保证信息可溯源。
3. **JSON Schema 强制输出与解析兜底（升级 `Planner`）**：
   * Prompt 明确要求按同片区地理聚类安排每日景点，减少跨区往返，并为每个主要室外活动提供 `backup_plan`（雨天/排队备选方案）。
   * 调用模型时开启 `response_format={"type": "json_object"}`，后端编写统一解析器（自动剥离 Markdown 代码块标记 + Pydantic 字段校验 + 失败自动带报错信息重试 1 次），确保前端绝不因格式错乱崩溃。

### 3.2 生成—评估—修正反思闭环模块（对应方向 2）

采用 **“确定性代码规则 + LLM 语义评审”** 双层把关，避免纯 LLM 自评流于形式：

* **第一层：Python 规则硬校验（零成本、100% 准确）**
  * 天数校验：`len(days) == num_days` 且日期连续对应 `start_date`。
  * 预算校验：`estimated_total_cost <= budget_limit * 1.05`（允许 5% 浮动），同时核对各天花费加总与总预算一致性。
  * 节奏校验：“悠闲”模式单日核心活动 `<= 3` 个，“适中” `<= 4` 个，“特种兵” `<= 6` 个。
* **第二层：Critic Agent 四维软评审**
  * 将“用户需求 + 用户长期画像 + 规则硬校验报错 + 行程初稿 JSON”交给独立的 Critic Prompt，从 4 个维度（1~10 分）严格打分：
    1. **路线顺路度（`route_efficiency`）**：检查同一天内 `district` 是否频繁跨区折返。
    2. **时间与体力节奏（`pacing_balance`）**：核查 `time_slot` 是否重叠、是否适合同行人群（如老人/亲子）。
    3. **偏好与约束契合度（`preference_match`）**：核查是否触犯长期忌口/不喜欢项。
    4. **内容实用性（`practicality`）**：核查交通衔接、预约提示与备选方案是否具体可落地。
* **收敛控制与可视化**：
  * 当“规则硬校验未通过”或“平均分 `< 8.0`”或“存在任一单项 `< 7`”且当前轮次 `< 2` 时，触发 Planner 定向修正；修正后重新评估一次，最多迭代 2 轮保证响应速度与成本可控。
  * 完整保存每一轮的评分、发现的问题清单和修改摘要，在前端 **「AI 反思修正报告」** Tab 中直观呈现“初稿 vs. 终稿”的分数跃升与修改细节。

### 3.3 双层记忆与版本管理模块（对应方向 1）

* **长期记忆（跨会话持久化）**：
  * **用户画像（`user_profiles`）**：记录固定偏好（如饮食习惯、默认节奏、偏爱主题、雷区/不喜欢项）。左侧边栏支持手动增删标签。
  * **自动偏好提炼（`Memory Extractor`）**：当用户在多轮微调中说出通用偏好（如“我以后都不想早上8点前起床”、“我不吃辣”）时，后台异步分析对话内容，提取候选偏好标签并弹窗询问用户是否写入长期记忆。
  * **历史行程档案（`trips`）**：所有生成的行程自动落盘，侧边栏按时间倒序展示，点击即可秒级恢复完整看板与聊天记录。
* **短期记忆（会话内迭代与版本栈）**：
  * **局部微调（`/refine`）**：用户在右侧对话框输入修改意见（例如“Day 2 下午换成室内博物馆，预算降 300 元”），后端将“当前版本行程 JSON + 最近 6 轮对话历史 + 用户长期画像”传给 Planner，指令其**仅修改受影响节点、保留其他日程稳定**，并返回结构化新行程及 `change_summary`（改动摘要）。
  * **版本栈与一键回退（`itinerary_versions`）**：反思修正及每次对话微调均递增版本号（v1, v2, v3...），用户可在界面随时查看历史版本列表并一键回退到任意版本。

### 3.4 现代前端工作台与结果导出模块（对应方向 5）

#### 1. 三栏工作台布局原型（线框说明）

```text
+-------------------+---------------------------------------------+------------------------+
|  [左侧栏 240px]   |             [中间主画布 自适应]              |    [右侧微调栏 320px]  |
|                   |                                             |                        |
| [+ 新建旅行规划]  |  成都 4 日慢节奏之旅   [版本: v2 ▾] [导出 ▾] |  AI 行程微调助手       |
|                   |  +-------+ +--------+ +--------+ +--------+ |                        |
| 长期偏好记忆标签  |  |4天3晚 | |¥3,650  | |9.1/10  | |悠闲节奏| |  [用户] Day 2 下午   |
| [不吃辣] [历史控] |  +-------+ +--------+ +--------+ +--------+ |  太赶，换个室内景点    |
| [+ 编辑偏好]      |                                             |                        |
|                   |  [逐日时间轴] [预算分析] [AI反思报告] [来源] |  [AI] 已将 Day 2 下午  |
| 历史行程列表      |  -----------------------------------------  |  调整为成都博物馆，    |
| • 成都 4 日游 (当前)|  Day 1 (12-20) 老城烟火与蜀汉历史  ¥880   |  已生成 v3 版本。      |
| • 京都 5 日游     |   09:30-12:00 武侯祠博物馆  [武侯区] ¥50    |  [检测到新偏好: 喜室内]|
| • 青岛 3 日游     |    🚇 地铁3号线高升桥站步行10分钟           |  [存入长期记忆]        |
|                   |    ☔ 备选：遇雨延长室内展馆停留            |                        |
| [⚙ API Key设置]   |   12:30-14:00 ...                           |  [输入框: 输入修改意见] |
+-------------------+---------------------------------------------+------------------------+
```

#### 2. 多格式结果导出升级
* **精准时段 `.ics` 日历导出**：彻底弃用原版 `Day (\d+)` 正则匹配。直接遍历 JSON 中每日的 `date` 与每条活动的 `time_slot`（如 `09:30 - 12:00`），生成带准确开始/结束时间戳、地点（`LOCATION`）、交通及备选说明（`DESCRIPTION`）的独立日程事件；若某条活动无明确小时，则按 RFC 5545 规范设为全天事件（`dtend = date + 1 day`），彻底修复原版兼容性问题。
* **Markdown 攻略导出**：后端直接将 JSON 渲染为层次清晰的 Markdown 行程手册，包含总览、预算表、逐日清单与参考来源，一键下载。
* **打印 / 导出 PDF**：前端提供专用的打印样式表（`@media print` 隐藏左右栏与按钮），点击“导出 PDF”直接唤起浏览器高保真打印保存。

### 3.5 零密钥动态配图服务（Wikimedia + 本地兜底）

为解决未预置目的地在前端缺乏实景配图导致的视觉退化问题，同时保持系统“零额外 API Key 注册”的轻量部署特性，后端新增独立的 `backend/services/image_resolver.py` 模块，在反思闭环通过、最终落盘前异步并发为行程封面与核心活动匹配图片。

1. **四级瀑布流取图策略（Waterfall）**
   * **Tier 0（本地预置优先）**：命中已生成高精封面的预置城市（如成都、京都、青岛）或已缓存记录时，直接返回本地静态路径，零网络延迟。
   * **Tier 1（Wikipedia PageImages API，精准地标主力）**：依次检索 `zh.wikipedia.org/w/api.php` 与 `en.wikipedia.org/w/api.php`（参数 `action=query&generator=search&gsrlimit=3&prop=pageimages&piprop=thumbnail`），无需鉴权即可获取城市风光与知名景点/博物馆实拍缩略图。
   * **Tier 2（Wikimedia Commons API，场景与美食补位）**：若维基词条无主图（常见于街区、菜系、酒店氛围），使用 Planner 生成的英文 `image_query` 检索 `commons.wikimedia.org/w/api.php`（`gsrnamespace=6`，限定 `filetype:bitmap`）。
   * **Tier 3（本地分类兜底，100% 不裂图）**：若超时、离线或小众私房菜/店铺无公开实景图，按活动 `category` 自动回退至本地静态图库（`dining -> /assets/food-sichuan.png`，`sightseeing/culture -> /assets/cat-culture.png`，`accommodation -> /assets/cat-hotel.png`，Hero 封面回退至默认风景图）。

2. **画质与构图过滤规则**
   * 仅接受 `image/jpeg`、`image/png`、`image/webp`，剔除 `.svg` / `.gif` / `.tif`。
   * 过滤文件名包含 `map`、`logo`、`flag`、`icon`、`locator`、`coat_of_arms`、`diagram`、`seal` 等非实景词条配图。
   * **Hero 封面图（`cover_image`）**：请求 `pithumbsize=1200`，强制校验横图比例（`width >= height * 1.15`），避免竖图裁剪失真。
   * **活动卡片图（`image_url`）**：请求 `pithumbsize=640`，过滤宽或高小于 `300px` 的低清缩略图。

3. **SQLite 持久化缓存与本地镜像（防演示跨网波动）**
   * 在 SQLite 新增 `image_cache` 表，按 `query_key` 缓存解析结果，重复查询秒级命中。
   * 首次从 Wikimedia 命中合法图片后，后端顺手将其压缩缩略图异步下载至 `backend/static/img_cache/<sha1>.jpg` 并通过 FastAPI 静态目录 `/static/img_cache/` 暴露给前端，彻底消除答辩现场外网图片加载慢或失效风险。
   * 严格设置单次请求超时 `3.5s`、全局并发上限 `Semaphore(4)` 且开启 `httpx` 系统代理感知（`trust_env=True`）；配图失败仅记录警告并静默降级至 Tier 3，**绝不阻塞或中断行程生成主流程**。

---

## 4. 数据结构与接口契约（Data & API Spec）

### 4.1 核心 JSON Schema

#### A. 结构化行程单（`ItineraryData`）
```json
{
  "trip_title": "成都 4 日慢节奏美食文化之旅",
  "destination": "成都",
  "start_date": "2026-12-20",
  "num_days": 4,
  "budget_limit": 4000,
  "estimated_total_cost": 3650,
  "weather_and_tips": "12月下旬气温约 5~11°C，偏湿冷，建议携带防风外套；热门博物馆需提前3天预约。",
  "budget_breakdown": {
    "accommodation": 1400,
    "dining": 1100,
    "tickets_and_activities": 650,
    "local_transport": 500
  },
  "days": [
    {
      "day": 1,
      "date": "2026-12-20",
      "theme": "老城烟火与蜀汉历史",
      "daily_cost": 880,
      "activities": [
        {
          "time_slot": "09:30 - 12:00",
          "name": "武侯祠博物馆",
          "district": "武侯区",
          "category": "sightseeing",
          "estimated_cost": 50,
          "transport_tip": "地铁3号线高升桥站步行10分钟",
          "description": "红墙竹影核心游览区，建议早到避开旅行团。",
          "backup_plan": "若遇降雨可延长室内展馆停留时间"
        }
      ],
      "accommodation": {
        "name": "春熙路周边精品酒店",
        "area": "锦江区",
        "estimated_cost": 350
      }
    }
  ]
}
```

#### B. 反思评审报告（`CritiqueReport`）
```json
{
  "round": 1,
  "rule_check_passed": false,
  "rule_violations": ["总预估花费 4350 元超出预算上限 4000 元"],
  "scores": {
    "route_efficiency": 7,
    "pacing_balance": 8,
    "preference_match": 9,
    "practicality": 8
  },
  "overall_score": 8.0,
  "issues": ["Day 2 上午都江堰、下午回市区熊猫基地，跨区通勤耗时过长"],
  "revision_instructions": "将熊猫基地调整至 Day 3 上午；压缩 Day 2 晚餐预算至 300 元以内。",
  "passed": false
}
```

### 4.2 SQLite 数据库表设计

| 表名 | 字段清单 | 说明 |
| :--- | :--- | :--- |
| `user_profiles` | `id (PK)`, `dietary_prefs (TEXT)`, `default_pace (TEXT)`, `interests_json (TEXT)`, `dislikes_json (TEXT)`, `updated_at (DATETIME)` | 存储全局用户长期记忆画像（默认单用户 `id=1`） |
| `trips` | `id (PK, UUID)`, `title (TEXT)`, `destination (TEXT)`, `start_date (TEXT)`, `num_days (INT)`, `budget_limit (FLOAT)`, `constraints_json (TEXT)`, `research_sources_json (TEXT)`, `current_version (INT)`, `created_at (DATETIME)` | 历史行程主表，保存原始需求约束与联网调研引用链接 |
| `itinerary_versions` | `id (PK, AI)`, `trip_id (FK)`, `version_num (INT)`, `itinerary_json (TEXT)`, `critique_logs_json (TEXT)`, `change_summary (TEXT)`, `created_at (DATETIME)` | 行程版本栈：完整留存每版 JSON 与对应的反思评审记录 |
| `chat_messages` | `id (PK, AI)`, `trip_id (FK)`, `role (TEXT)`, `content (TEXT)`, `related_version (INT)`, `created_at (DATETIME)` | 短期会话记录表，支撑右侧多轮微调上下文 |

### 4.3 RESTful API 与 SSE 协议规范

| 接口 | 方法 | 请求/响应要点 |
| :--- | :--- | :--- |
| `/api/profile` | `GET` / `PUT` | 获取或更新长期用户偏好画像 |
| `/api/trips` | `GET` | 获取历史行程摘要列表（按创建时间倒序） |
| `/api/trips/{trip_id}` | `GET` / `DELETE` | 获取行程详情（含当前版本、版本列表、反思日志、聊天记录）/ 删除行程 |
| `/api/trips/generate` | `POST` | 接收结构化需求（及可选请求头 API Key），返回 **SSE 流**，依次推送事件：`step`（进度状态）、`sources`（搜索来源）、`draft`（初稿完成）、`critique`（单轮评审结果）、`final`（最终落盘结果与 `trip_id`）、`error` |
| `/api/trips/{trip_id}/refine` | `POST` | 接收 `{ "message": "局部修改意见" }`，返回 **SSE 流**（`step` → `final` 新版本 + `change_summary` + 可选 `suggested_memories` 候选长期偏好） |
| `/api/trips/{trip_id}/rollback/{version_num}` | `POST` | 将 `trips.current_version` 切换至目标历史版本并返回该版本行程 JSON |
| `/api/trips/{trip_id}/export` | `GET` | Query 参数 `format=ics` 或 `format=md`，返回对应文件流下载 |

---

## 5. 项目目录结构与实施计划

### 5.1 工程目录规范

```text
ai-travel-agent-pro/
├── docs/
│   └── DESIGN.md                     # 本设计文档（同步作为 AI 编码上下文）
├── backend/
│   ├── requirements.txt              # fastapi, uvicorn, pydantic, openai, icalendar, python-dotenv
│   ├── main.py                       # FastAPI 路由注册、CORS 配置、静态文件/入口
│   ├── config.py                     # 环境变量与 DeepSeek 模型配置
│   ├── schemas.py                    # Pydantic v2 强类型数据模型
│   ├── database.py                   # SQLite 初始化与 CRUD 封装
│   ├── agents/
│   │   ├── llm_client.py             # DeepSeek 客户端封装 + JSON 解析重试工具
│   │   ├── researcher.py             # 四维定向联网调研 + 引用提取
│   │   ├── planner.py                # 行程初稿生成、反思修正、多轮局部微调
│   │   ├── critic.py                 # Python 规则硬校验 + Critic LLM 四维评审
│   │   ├── memory_extractor.py       # 对话长期偏好提取器
│   │   └── orchestrator.py           # 状态流编排与 SSE 事件生成器
│   └── services/
│       └── exporter.py               # 精准时段 ICS 与 Markdown 导出
└── frontend/
    ├── package.json                  # react, vite, tailwindcss, lucide-react, recharts
    └── src/
        ├── types/travel.ts           # 与后端 schemas.py 对齐的 TS 接口定义
        ├── api/client.ts             # Fetch API 与 SSE 流式读取封装
        ├── components/
        │   ├── Sidebar.tsx           # 左侧：长期偏好标签 + 历史行程列表
        │   ├── TripFormModal.tsx     # 新建行程结构化表单弹窗
        │   ├── ProgressStepper.tsx   # 生成中实时步骤与反思进度条
        │   ├── ItineraryBoard.tsx    # 中间：总览指标 + 逐日时间轴卡片
        │   ├── BudgetChart.tsx       # 预算分布饼图/柱状图
        │   ├── CritiquePanel.tsx     # 反思报告对比面板（初稿 vs 终稿）
        │   └── ChatRefiner.tsx       # 右侧：多轮对话微调 + 偏好记忆采纳 + 版本切换
        └── App.tsx                   # 三栏主框架与全局状态管理
```

### 5.2 三周里程碑与下周每日执行计划

* **第一周（当前周）**：完成《设计文档》定稿，确认 JSON Schema、数据库表结构与前后端接口契约。
* **第二周（开发、测试与完善）**：
  * **Day 1**：搭建项目骨架，完成 `schemas.py`、`database.py`、`llm_client.py` 与 `researcher.py`。
  * **Day 2**：完成 `planner.py`、`critic.py`（硬校验+软评审）与 `orchestrator.py`（SSE 流），通过 Swagger `/docs` 跑通完整闭环。
  * **Day 3**：使用 Mock 数据搭建 React 三栏工作台骨架、新建表单弹窗与逐日时间轴卡片，打磨视觉细节。
  * **Day 4**：联调前端 SSE 生成流程、预算图表（`recharts`）与 AI 反思修正报告面板。
  * **Day 5**：实现双层记忆全链路（偏好标签读写、多轮对话局部修改、候选偏好提取弹窗、版本一键回退）。
  * **Day 6**：实现精准时段 `.ics` / Markdown / 打印 PDF 导出，完成端到端集成测试与边界异常修复。
  * **Day 7**：准备 3 组高区分度验收测试数据，撰写 README 与演示脚本。
* **第三周（验收答辩）**：现场演示完整功能闭环与代码架构讲解。

---

## 6. 测试与验收方案

### 6.1 核心功能测试用例

| 编号 | 测试场景 | 输入/操作 | 预期验收结果 |
| :--- | :--- | :--- | :--- |
| **TC-01** | 反思闭环触发与自纠错 | 设定极严预算（如“北京 4 天，预算 1500 元，悠闲节奏”） | 第 1 轮规则硬校验或 Critic 发现超支/安排过满，自动触发第 2 轮修正；反思面板清晰展示修正前后评分与预算变化。 |
| **TC-02** | 长期记忆注入与自动提炼 | 预先添加长期偏好“不吃辣、带老人”；微调时输入“我平时不喜欢早上9点前出门” | 生成行程主动避开辛辣重口餐厅与高强度爬山；系统自动识别“不早起”并弹出加入长期记忆提示。 |
| **TC-03** | 短期记忆多轮微调与版本回退 | 对已生成行程连续发出 2 条局部修改指令，随后点击回退至 `v1` | 每次修改仅变动目标天数，版本号递增（v1→v2→v3）；点击回退后中间看板立即恢复 `v1` 内容且数据持久化不丢失。 |
| **TC-04** | 精准时段 `.ics` 导入兼容 | 选定出发日期 `2026-12-20` 生成 3 天行程，导出 `.ics` 并导入系统日历 | 日历中正确出现在 12 月 20~22 日对应具体小时时段（如 `09:30-12:00`），含中文标题、地点与备选方案，无乱码或日期错位。 |
| **TC-05** | 异常与容错测试 | 故意断网、输入无效 API Key 或模拟 LLM 返回非标准 JSON | 后端捕获异常并通过 SSE `error` 事件友好提示，不产生未捕获崩溃；非标准 JSON 自动触发容错解析或重试。 |

### 6.2 验收演示主线建议（5 分钟精华流程）

1. **痛点对比（30 秒）**：简要展示原版 Streamlit 单页纯文本的局限，引出架构升级（记忆 + 反思 + 规划质量 + 现代前端）。
2. **现场实时生成（1.5 分钟）**：设定含长期偏好的结构化需求，展示 **SSE 实时步骤条**如何依次走完“联网调研 → 初稿规划 → 规则与 Critic 打分 → 定向修正”。
3. **亮点深挖（1.5 分钟）**：切到 **「AI 反思修正报告」** 和 **「预算分析」** 展示闭环自纠错效果与引用溯源。
4. **记忆与微调（1 分钟）**：在右侧对话框发一条局部改行程指令并触发偏好自动提炼，随后演示**版本一键回退**与切换历史行程。
5. **落地输出（30 秒）**：导出 `.ics` 并直接双击展示系统日历中的精准时段排期。
