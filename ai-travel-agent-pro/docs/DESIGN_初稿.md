# AI Travel Agent Pro 二次开发设计文档（初稿）

> **文档定位**：课程二次开发设计方案 & 研发规范（开发前初稿，待进入编码与测试阶段）  
> **参考基线**：原 `ai_travel_agent` 项目，含本地版 `local_travel_agent.py`（Streamlit + Agno + Ollama `llama3.2` + SerpAPI）与云端版 `travel_agent.py`（Streamlit + DeepSeek `deepseek-flash` + `deepseek_web_search`）  
> **拟定技术栈**：FastAPI 后端 + SQLite 本地持久化 + DeepSeek `deepseek-flash`（内置 `deepseek_web_search`）+ 单文件零构建现代前端工作台（HTML5 + Tailwind CSS + Chart.js + Leaflet）  
> **开发模式**：单人全栈开发（前后端解耦，保留 Live / Mock 双模式以便联调与演示）

---

## 1. 项目背景、基线拆解与二次开发目标

### 1.1 基线系统现状与局限

原 `ai_travel_agent` 提供了本地与云端两个单页 Streamlit 入口，核心流程均为 `Researcher → Planner` 单向串行执行并导出基础 `.ics` 文件。其核心模块与典型痛点拆解如下：

| 模块位置 | 基线实现 | 核心局限 |
| :--- | :--- | :--- |
| 需求输入层 | 仅接收「目的地 + 天数」两个参数，密钥未填写时页面不可用 | 缺少出发日期、预算上限、同行人群、出行节奏与兴趣禁忌等关键约束 |
| 调研节点（Researcher） | 本地版用 Ollama + SerpAPI 仅生成 3 条泛化搜索词；云端版虽接 `deepseek_web_search`，但提示词未显式要求覆盖当季气候、票务预约与避坑 | 信息覆盖面不稳定，未注入用户长期偏好，难以支撑可执行排期 |
| 规划节点（Planner） | 基于调研文本单向生成无结构自由文本 | 无法精确统计分项预算与每日跨度，难以做结构化前端渲染，且容易跨区折返或超支 |
| 状态与存储 | 仅依赖 `st.session_state.itinerary` 临时缓存单次文本 | 页面刷新即丢失，无历史行程库、无长期用户画像、不支持多轮局部微调与版本回退 |
| 质量保障 | 生成即终点，无规则校验或反思评审环节 | 缺少“生成—评估—修正”自纠错闭环，行程漏天、节奏失衡或违背偏好无法自动拦截 |
| 交互与导出 | Streamlit 同步阻塞转圈；`.ics` 仅用正则 `Day (\d+)` 切分，默认从当天排期且全天事件 `DTEND == DTSTART` | 等待过程缺乏阶段反馈；中文标题（如“第 1 天”）匹配失败，且全天事件在部分日历客户端兼容性差 |

### 1.2 二次开发五大方向规划总览

本次二次开发拟完整覆盖记忆、反思、工具扩展、规划质量、交互与导出五大改造方向，并额外规划「地点细节只读咨询」作为单站问答护栏，形成端到端工程闭环：

| 二次开发方向 | 拟定核心改造方案 | 规划落点模块 |
| :--- | :--- | :--- |
| **（1）双层记忆** | 长期记忆（SQLite 用户画像跨 Agent 注入、对话偏好自动提炼确认入库、历史行程档案）+ 短期记忆（多轮对话最小改动微调、意图越界保护、版本栈与一键回退） | `database.py`、`planner.py`、`memory_extractor.py` |
| **（2）反思闭环** | Python 确定性规则硬校验（天数/日期/预算/节奏/地理跨度与折返）+ Critic Agent 四维软评审 + 最多 2 轮定向修正与报告可视化 | `critic.py`、`planner.py`、`orchestrator.py` |
| **（3）工具扩展** | 零密钥接入开源地理编码（Photon/Nominatim + 缓存 + 防飞线）与 Wikimedia 实景配图服务（候选打分 + 本地镜像缓存 + 分类兜底） | `geo_resolver.py`、`image_resolver.py` |
| **（4）规划质量** | 8 维结构化需求输入、四维定向联网调研与来源溯源、全系统 `ItineraryData` JSON 数据总线、文案字数与检索词硬约束、Pydantic 校验重试 | `schemas.py`、`researcher.py`、`llm_client.py` |
| **（5）交互与导出** | 三栏现代前端工作台、SSE 六步进度遮罩、5 大主画布视图（含 Leaflet 路线地图与图片灯箱）、RFC 5545 精准时段 `.ics` / Markdown / 打印 PDF 导出、Live/Mock 双模式 | `main.py`、`exporter.py`、`frontend/` |
| **扩展亮点：单站咨询** | 针对行程中某一站的只读细节问答（停车/开放时间/预约等），独立 Agent 与独立表存储，严格禁止改动行程与版本号 | `place_qa.py`、`orchestrator.py` |

---

## 2. 总体架构、技术选型与接口契约

### 2.1 技术选型与工程权衡

| 层级 | 拟选技术 | 选型理由与权衡 |
| :--- | :--- | :--- |
| **后端服务** | Python 3.10+ / FastAPI / Pydantic v2 / OpenAI SDK | 原生支持异步与 SSE 流式推送；Pydantic v2 用于强校验大模型输出 JSON；`httpx` 支撑地理与配图异步请求 |
| **大模型与搜索** | DeepSeek `deepseek-flash` + 服务端 `deepseek_web_search` | 复用云端基线能力，免去额外搜索 API 注册，中文长文本与 JSON 指令遵循稳定；同时封装统一配置层便于切换 Base URL 或模型 |
| **数据持久化** | SQLite（标准库 `sqlite3`） | 零运维单文件本地数据库，规划 7 张表覆盖画像、行程、版本栈、对话、地点问答与两类缓存 |
| **前端运行时** | 单文件零构建工作台（HTML5 + Tailwind CSS CDN + Chart.js + Leaflet 1.9.4 + 内联 SVG） | 在单人开发周期内主动规避前端打包配置与样式构建返工，将主要精力聚焦于多智能体后端闭环与交互打磨，并实现极简部署 |
| **前端契约层** | `frontend/src/types/travel.ts` 与 `frontend/src/api/client.ts` | 同步沉淀与后端 Schema 对齐的 TypeScript 类型与 SSE 客户端封装，为后续工程化迁移至 React + Vite 预留清晰边界 |
| **导出引擎** | Python `icalendar` / RFC 5545 规范拼接 + Markdown 模板 + `@media print` | 彻底替代正则切分，支持真实出发日期、精准起止时段、UTF-8 中文文件名与纯净 PDF 打印 |

### 2.2 系统分层架构图

```mermaid
flowchart TB
    subgraph FE["前端工作台（单文件零构建 HTML，支持 Live / Mock 双模式）"]
        SB["左侧边栏：长期记忆画像标签 + 历史行程库"]
        CC["中间画布：Hero 封面 / KPI 指标 / 5 大视图 Tab"]
        RP["右侧 AI 助手：多轮局部微调 + 单站只读咨询"]
        SS["SSE 六步进度遮罩 + 图片灯箱 + 表单/设置弹窗"]
    end

    subgraph BE["FastAPI 后端服务层"]
        API["REST 路由 & SSE 网关（main.py）"]
        ORC["多智能体编排器（orchestrator.py）"]
        EXP["导出服务（exporter.py）"]
        GEO["地理编码与距离校验（geo_resolver.py）"]
        IMG["零密钥动态配图（image_resolver.py）"]
    end

    subgraph AG["Agent 协作层（DeepSeek Flash）"]
        RS["Researcher 四维联网调研"]
        PL["Planner 初稿 / 定向修正 / 多轮微调"]
        CR["Critic 规则硬校验 + 四维软评审"]
        ME["Memory Extractor 长期偏好提炼"]
        PQ["Place QA 地点细节只读咨询"]
    end

    subgraph DB["SQLite 持久化存储（travel_agent.db）"]
        T1[("user_profiles")]
        T2[("trips")]
        T3[("itinerary_versions")]
        T4[("chat_messages")]
        T5[("place_qa_messages")]
        T6[("image_cache")]
        T7[("geo_cache")]
    end

    FE <-->|"REST + SSE（可选请求头 X-DeepSeek-API-Key）"| API
    API --> ORC
    API --> EXP
    ORC --> RS & PL & CR & ME & PQ
    ORC --> GEO & IMG
    ORC <--> DB
    API <--> DB
```

### 2.3 Agent 生成—评估—修正核心状态流转图

```mermaid
flowchart TD
    START(["用户提交 8 维结构化出行需求"]) --> MEM["Step 1: 读取 SQLite 长期记忆画像"]
    MEM --> RES["Step 2: Researcher 四维定向联网调研<br/>提取 url_citation 来源"]
    RES -->|"SSE: sources"| DRAFT["Step 3: Planner 生成结构化 JSON 初稿<br/>Pydantic 校验 + 失败带错重试"]
    DRAFT -->|"SSE: draft"| GEO1["Step 4a: 地理编码与距离计算<br/>Photon / Nominatim + 防飞线 + Haversine"]
    GEO1 --> CRITIC["Step 4b: 双层反思评估<br/>Python 规则硬校验 + Critic 四维打分"]
    CRITIC -->|"SSE: critique"| GATE{"收敛判定：<br/>硬校验通过 且 均分>=8.0 且 最低分>=7.0<br/>或 修正轮次已达 2 轮？"}
    GATE -->|"否：回传违规项与修改指令"| REVISE["Step 5: Planner 定向修正行程"]
    REVISE -->|"SSE: revise"| GEO2["重算修正后坐标与每日跨度"]
    GEO2 --> CRITIC
    GATE -->|"是"| IMG["Step 6a: Wikimedia 并发配图<br/>候选打分 + 本地镜像缓存 + 分类兜底"]
    IMG --> SAVE["Step 6b: 写入 trips / itinerary_versions / chat_messages"]
    SAVE -->|"SSE: final"| DONE(["前端渲染五维看板，进入多轮微调与单站咨询"])
```

### 2.4 规划工程目录结构

```text
ai-travel-agent-pro/
├── start_backend.ps1                     # Windows 一键建虚拟环境、装依赖、写种子数据并启动后端
├── docs/
│   └── DESIGN.md                         # 本设计文档
├── backend/
│   ├── requirements.txt                  # fastapi, uvicorn, pydantic, openai, icalendar, python-dotenv, httpx, pytest
│   ├── main.py                           # FastAPI 路由注册、CORS、静态资源 /static 与 /assets 挂载
│   ├── config.py                         # 路径、数据库、模型、CORS 与配图并发参数配置
│   ├── schemas.py                        # Pydantic v2 全量数据契约
│   ├── database.py                       # 7 张 SQLite 表初始化与 CRUD 封装
│   ├── seed_demo.py                      # 演示数据初始化脚本（成都 / 京都 / 青岛）
│   ├── agents/
│   │   ├── llm_client.py                 # DeepSeek 客户端封装、JSON 剥离解析与失败重试
│   │   ├── researcher.py                 # 四维定向联网调研 + 引用来源提取
│   │   ├── planner.py                    # 初稿生成、反思定向修正、多轮局部微调
│   │   ├── critic.py                     # Python 规则硬校验 + Critic 四维软评审
│   │   ├── memory_extractor.py           # 对话长期偏好候选提炼
│   │   ├── place_qa.py                   # 单站细节只读咨询 Agent
│   │   └── orchestrator.py               # 生成/微调 SSE 状态流编排与地点咨询编排
│   ├── services/
│   │   ├── exporter.py                   # RFC 5545 精准时段 ICS 与 Markdown 导出
│   │   ├── geo_resolver.py               # 坐标解析、缓存、防飞线与 Haversine 距离计算
│   │   └── image_resolver.py             # Wikimedia 检索、过滤打分、本地镜像与分类兜底
│   ├── tests/                            # 4 个 pytest 自动化测试套件
│   └── static/img_cache/                 # 运行时远端实景图本地镜像目录
└── frontend/
    ├── ai_travel_agent_pro_ai_new.html   # 单文件零构建现代前端工作台
    ├── assets/                           # 预置城市封面与分类兜底图
    └── src/                              # TypeScript 契约层（types/travel.ts、api/client.ts）及后续 React 扩展位
```

### 2.5 RESTful API 与 SSE 协议规范

| 接口路径 | 方法 | 请求与响应设计要点 |
| :--- | :--- | :--- |
| `/api/health` | GET | 服务健康检查，返回 `{"status": "ok"}` |
| `/api/profile` | GET / PUT | 读取或局部更新单用户（`id=1`）长期记忆画像 |
| `/api/trips` | GET | 返回历史行程摘要列表（按创建时间倒序，含封面与当前版本号） |
| `/api/trips/generate` | POST（SSE） | 接收 `TripRequest` 与可选请求头 `X-DeepSeek-API-Key`，流式推送生成全链路事件 |
| `/api/trips/{id}` | GET / DELETE | 获取行程完整详情（当前版本、版本栈、反思日志、对话、地点问答）/ 级联删除行程 |
| `/api/trips/{id}/refine` | POST（SSE） | 接收用户修改指令；若判定无实质改动则不创建新版本，否则递增版本并返回候选长期记忆 |
| `/api/trips/{id}/place-qa` | POST | 单站只读咨询；返回答案与来源且恒带 `itinerary_changed=false`（越界返回 404，缺 Key 返回 503，上游异常返回 502） |
| `/api/trips/{id}/rollback/{n}` | POST | 校验目标版本存在后将 `trips.current_version` 指向版本 `n`，保留完整历史栈不删旧版 |
| `/api/trips/{id}/export?format=ics\|md` | GET | 返回 ICS 或 Markdown 下载流，响应头采用 `filename*=UTF-8''` 兼容中文标题 |

**规划 SSE 事件序列**：
* **行程生成（`/api/trips/generate`）**：`step(memory)` → `step(researching)` → `sources` → `step(planning)` → `draft` → `step(geocoding)` → `step(critiquing)` → `critique` →（若未通过且未满 2 轮：`step(revising)` → `revise` → `step(geocoding)` → 返回 `critiquing`）→ `step(enriching_images)` → `step(saving)` → `final(trip_id, version_num, trip)`；任意阶段异常统一通过 `error(message)` 推送。
* **多轮微调（`/api/trips/{id}/refine`）**：`step(refining)` → 若未改动直接 `final(is_itinerary_change=false)`；若改动则 `step(geocoding)` → `step(refining done)` → `final(version_num, change_summary, assistant_reply, itinerary, suggested_memories)`。

---

## 3. 核心功能模块详细设计

### 3.1 结构化出行需求与 JSON 数据总线

为消除基线纯文本输出难以统计和渲染的问题，系统将在前后端之间建立统一的 Pydantic v2 强类型数据契约。

1. **8 维需求模型（`TripRequest`）**：采集目的地、出发日期、出行天数（后端允许 1~30 天，前端表单提供 1~10 天快捷滑块）、预算上限、同行人群（5 类）、节奏偏好（悠闲/适中/特种兵）、兴趣标签（7 类多选）以及补充说明。提交表单前，前端将在顶部预览即将注入的长期记忆约束。
2. **统一数据总线（`ItineraryData`）**：所有 Agent、地理服务、配图服务、前端视图与导出引擎均围绕同一份结构化行程 JSON 协同工作。

```python
# backend/schemas.py（规划核心契约）
class TripRequest(BaseModel):
    destination: str
    start_date: str
    num_days: int = Field(default=3, ge=1, le=30)
    budget_limit: float = 3000
    travelers: str = "朋友"
    pace: str = "适中"
    interests: List[str] = Field(default_factory=list)
    special_notes: str = ""

class ItineraryData(BaseModel):
    trip_title: str = ""
    destination: str = ""
    start_date: str = ""
    num_days: int = 1
    budget_limit: float = 0
    estimated_total_cost: float = 0
    cover_image_query: str = ""
    cover_image: str = ""
    weather_and_tips: str = ""
    budget_breakdown: BudgetBreakdown = Field(default_factory=BudgetBreakdown)
    days: List[DayPlan] = Field(default_factory=list)
```

* **预期效果**：同一份 JSON 数据可直接驱动逐日时间轴、预算分布图表、路线地图轨迹、AI 反思对比以及精准时段导出，避免多处解析不一致。

### 3.2 四维定向联网调研（Researcher 升级）

拟在 `backend/agents/researcher.py` 中强化系统提示词并结合用户 8 维需求与长期记忆，调用 DeepSeek 服务端 `deepseek_web_search` 工具强制覆盖四个维度：
1. 核心景点最新开放时间、实名预约要求与参考票价；
2. 当地特色餐饮与人均消费区间；
3. 交通便利的住宿片区与参考价位；
4. 出发月份气候特征、穿搭建议与常见避坑提示。

**降级与溯源设计**：
* 若上游网关暂不支持服务端工具调用，将自动回退至普通对话模式返回兜底调研摘要，确保流程不中断；
* 编写 `_extract_sources()` 从响应的 `annotations.url_citation` 中去重提取标题与链接，通过 SSE `sources` 事件实时推给前端，并持久化至 `trips.research_sources_json`，在前端「调研来源」Tab 供用户点击溯源。

### 3.3 Planner 初稿生成：硬约束与解析兜底

拟在 `backend/agents/planner.py` 与 `backend/agents/llm_client.py` 中通过“三类提示词硬约束 + 双层容错解析”保证输出稳定性与可读性：

1. **业务约束**：`days` 数量严格等于 `num_days` 且日期连续；`estimated_total_cost` 不得超过 `budget_limit`（允许最多 5% 浮动）且与分项之和一致；同日景点按片区聚类；严格遵守长期记忆禁忌；室外活动须提供具体 `backup_plan`。
2. **文案长度硬约束（`WORDING_RULES`）**：从源头防止前端出现“文字墙”——`weather_and_tips` 限 60~80 字、`description` 限 25~40 字、`transport_tip` 限 25 字、`backup_plan` 限 25 字。
3. **配图检索词约束（`IMAGE_QUERY_RULES`）**：要求 `cover_image_query` 必须为 2~3 个英文实词的地标/城市名（禁用 `with/view/night/scenery/photo` 等修饰词），`image_query` 必须为 2~4 词以内的具体景点或菜系实体名，以提高后续 Wikimedia 召回率。
4. **双层 JSON 解析与校验重试**：调用接口开启 `response_format={"type": "json_object"}`，统一剥离可能夹带的 Markdown 代码块；若 JSON 解析失败则附带报错信息自动重试；通过 JSON 解析后再交由 `ItineraryData.model_validate()` 校验，字段类型或必填项异常时带 Pydantic 报错再重试 1 次。

### 3.4 双层反思闭环：规则硬校验 + Critic 四维评审 + 定向修正

为避免纯 LLM 自我评价流于形式，拟在 `backend/agents/critic.py` 中设计“确定性规则 + 语义评审”双层反思机制：

**第一层：Python 确定性规则硬校验（零成本、确定性高）**

| 校验项 | 拟定硬规则 |
| :--- | :--- |
| 天数与日期 | 校验 `len(days) == num_days`，并按 `start_date` 逐日推算比对日期连续性 |
| 预算红线 | 校验 `estimated_total_cost <= budget_limit * 1.05` |
| 节奏密度 | 设定单日活动上限 `PACE_LIMITS = {"悠闲": 3, "适中": 4, "特种兵": 6}` |
| 地理跨度与折返 | 基于坐标执行 Haversine 球面距离计算：相邻站直线距离 > 18 km 告警；单日累计跨度 > 25 km（特种兵 35 km）告警；连续三站 `A→B→C` 折返比 `(AB + BC) / AC > 2.2` 且两段均 > 4 km 告警 |

**第二层：Critic Agent 四维软评审**
* 接收用户需求、长期画像、规则校验结果及完整行程 JSON，从**路线顺路度（`route_efficiency`）、时间与体力节奏（`pacing_balance`）、偏好与约束契合度（`preference_match`）、内容实用性（`practicality`）**四维进行 1~10 分评分，输出 `issues` 清单与可执行 `revision_instructions`。
* **收敛判定公式**：`passed = rule_check_passed and overall_score >= 8.0 and min_score >= 7.0`。
* **迭代上限与容错**：不通过且未达 2 轮时，驱动 `revise_itinerary` 定向修补缺陷并重算地理坐标后复审；最多执行 2 轮防止死循环与延迟失控；若 Critic 调用异常则启用 `_fallback_report` 给出保守分数继续驱动修正。
* **前端呈现**：在「AI 反思报告」Tab 中展示 Round 1 → Round 2 评分跃升、四维对比进度条、规则校验明细及修改指令。

### 3.5 短期记忆：多轮对话局部微调与意图越界保护

拟在 `planner.py` 的 `refine_itinerary` 与 `orchestrator.py` 中设计会话内迭代机制，解决“改一处全盘重写”和“闲聊污染版本栈”两个典型问题：

1. **先判意图，再最小改动**：输入「当前版本 JSON + 长期画像 + 最近 6 条对话历史 + 本次指令」，强制模型输出 `{"is_itinerary_change", "itinerary", "change_summary", "assistant_reply"}`。
2. **越界与模糊指令护栏**：
   * 若发言与行程调整无关（如写代码、算法题、翻译、常识问答），强制设置 `is_itinerary_change=false`，`itinerary` 原样返回、不回答无关问题本身，仅礼貌说明职责范围并给出可调整示例；
   * 若指令过于模糊无法定位修改节点，同样置 `is_itinerary_change=false` 并在回复中追问具体日期或景点。
3. **后端二次防污染兜底**：即使模型声称有改动，后端仍比对 `new_itinerary.model_dump() == current.model_dump()`，若无实质内容差异则强制回退为无改动，不生成新版本，助手消息 `related_version` 置空；发生实质改动时保留原预算上限与同名活动配图，仅对新增或缺失坐标的活动补做地理编码。

### 3.6 长期记忆：用户画像、自动注入与偏好提炼

1. **持久化存储**：通过 `user_profiles` 表保存全局饮食禁忌、默认节奏、兴趣列表与雷区列表，支持通过 `PUT /api/profile` 局部更新。
2. **全链路自动注入**：将格式化后的长期记忆同步注入 Researcher 调研、Planner 初稿/修正/微调与 Critic 偏好契合度评审四个环节。
3. **对话偏好自动提炼（`memory_extractor.py`）**：每次多轮微调并行分析用户发言，区分“一次性局部调整”与“可跨会话复用的长期偏好”，过滤非法字段及已存在标签后返回候选列表；前端在助手回复下方弹出确认卡片，由用户点击「存入长期记忆 / 暂不保存」，实现可控的人机共治记忆闭环。

### 3.7 版本栈管理与一键回退

* 每次反思定稿或实质性微调均通过 `database.py` 的 `add_version()` 递增 `version_num` 写入 `itinerary_versions`，保留完整 JSON 快照、反思日志与改动摘要（限 40 字）。
* 前端 Hero 右上角提供版本切换下拉菜单：选择历史版本先进入琥珀色提示条标记的**只读预览模式**，用户确认后点击「回退并设为当前版本」调用 `/api/trips/{id}/rollback/{n}` 切换 `trips.current_version`，全过程不删除任何历史版本，支持随时再次切回。

### 3.8 地点细节只读咨询（只读旁路护栏）

针对用户查看行程时常有“这一站好不好停车 / 需不需要提前买票 / 带老人方不方便”的实用需求，拟在 `backend/agents/place_qa.py` 中设计独立的只读咨询能力：

1. **类型级隔离**：`generate_place_answer()` 仅接收当日 `DayPlan` 与单站 `Activity` 的文本上下文，不接收也不返回 `ItineraryData`，从代码结构上杜绝误改行程。
2. **联网核实与边界拒答**：系统提示词要求优先调用 `deepseek_web_search` 核实开放时间、票价与停车信息（查不到时明确声明未核实、禁止编造），字数控制在 200 字以内；若用户试图在此改时间、换景点或压预算，直接拒绝并引导使用常规微调模式。
3. **独立表与线程隔离**：问答记录写入独立的 `place_qa_messages` 表，按 `trip_id + version_num + day + activity_index + activity_name` 隔离会话线程，支持查阅历史版本站点而不影响 `current_version`，删除行程时级联清理。
4. **交互复用**：每张活动卡片提供「问问这一站」按钮，点击后在右侧 AI 助手输入框上方挂载绿色“只读引用条”并展示 4 个快捷问题（停车、开放时间、预约买票、老幼友好），避免重复弹窗遮挡主画布。

### 3.9 地理编码、路线校验与交互式路线地图

拟在 `backend/services/geo_resolver.py` 中实现零密钥空间解析与校验服务，补齐工具扩展方向并增强反思硬校验的真实性：

1. **三级解析链路与熔断**：按 `geo_cache`（SQLite）→ Photon → Nominatim 顺序并发解析缺失坐标的活动（`Semaphore(4)`、单请求超时 4s、`trust_env=True` 感知代理）。Photon 与 Nominatim 各自独立熔断；Nominatim 严格遵守官方限流，通过全局时间槽排队保证 1.1s 请求间隔。
2. **查询降级与城市中心防污染**：活动优先按「目的地 + 清洗后活动名」检索，失败后退化至「目的地 + 片区」；城市中心坐标优先查 Nominatim 并使用独立缓存前缀（`city2:*`），避免同名村镇污染。
3. **防跨省飞线与聚簇兜底**：候选点距城市中心超过 80 km 且片区不属于远郊区县时予以剔除；若城市中心本身偏差导致候选全被拒，但至少 2 个被拒候选相互距离 ≤ 30 km，则自动以该聚簇为基准重新接纳。
4. **距离计算与前端地图联动**：使用 Haversine 公式累计每日 `total_distance_km` 供 Critic 硬校验使用；前端「路线地图」Tab 使用 Leaflet 1.9.4 按天分色绘制轨迹与序号点，相邻站跨度 > 18 km 的线段高亮为**红色虚线与红色距离浮标**，支持双底图切换（OSM 柔和中文 + 失败降级 / ArcGIS 街道）及地图与时间轴双向定位跳转。

### 3.10 零密钥动态实景配图服务

拟在 `backend/services/image_resolver.py` 中构建免注册第三方图库 API Key 的动态实景配图管线：

1. **查询词清洗与降级阶梯**：剥离括号、副标题及英文停用词，最多保留前 3 个实词；封面按 `cover_image_query` → `"{目的地核心} skyline"` → `destination` 降级，活动按 `image_query` → 活动名降级。
2. **分语种检索与快速模式**：中文优先查 `zh.wikipedia.org`（`pageimages`，`pithumbsize=1200`），英文查 `en.wikipedia.org` 与 `commons.wikimedia.org`；开启 `fast_mode` 单源命中即返回，未命中再补查 Commons 以降低 429 限流风险。
3. **脏图过滤与构图打分**：仅保留 `jpeg/png/webp` 位图，剔除 `.svg/.gif` 及名称含 `map/logo/flag/icon/locator/coat_of_arms/diagram/seal/chart/plan` 的非实景图；过滤宽高 < 240 px 的低清图；封面优先挑选高分横图（`width/height >= 0.9`，`>=1.25` 加权优先）。
4. **并发预算与本地镜像**：单请求超时 3.0s、单图 10s、整轮总预算 15s、API 并发 1、最多重试 2 次、连续失败 4 次熔断；仅当远端图片成功下载至 `backend/static/img_cache/<sha1>.<ext>` 后才写入 `image_cache` 缓存表；未命中或离线时封面回退预置城市图或自动生成带城市名的 SVG 占位封面，活动按分类回退 `frontend/assets/` 本地图，保证页面零裂图且永不阻塞主流程。

### 3.11 SSE 实时进度与六步流式交互

后端 `orchestrator.py` 通过异步生成器输出标准 `event: <type>\ndata: <json>\n\n` 帧，路由设置 `Cache-Control: no-cache` 与 `X-Accel-Buffering: no`。前端编写 `consumeSSEStream` 基于 `fetch` + `ReadableStream` 按块解析，驱动覆盖在中间画布上的六步进度遮罩：

| 进度步骤 | 面向用户的友好文案 | 对应后端事件 |
| :--- | :--- | :--- |
| 1 | 读取个人偏好与长期记忆 | `step=memory` |
| 2 | 联网调研当地景点、餐饮与气候 | `step=researching` / `sources` |
| 3 | 编排逐日路线与预算初稿 | `step=planning` / `draft` |
| 4 | 校验路线顺路度与预算合规性 | `step=geocoding` / `critiquing` / `critique` |
| 5 | 按评审建议深度优化行程 | `step=revising` / `revise` |
| 6 | 匹配实景配图并保存行程版本 | `step=enriching_images` / `saving` / `final` |

前端同时对日志中的内部技术术语进行脱敏转换（如 `deepseek_web_search → 联网搜索`、`SQLite → 偏好库`），并在 Critic 触发修正时将第 4 步标为警示态、第 5 步置为运行态，让反思闭环过程直观可见。

### 3.12 现代三栏前端工作台设计

前端规划为「左（可折叠侧栏 72~292px）— 中（自适应五维主画布）— 右（可拖拽 AI 助手 320~680px，宽屏记忆宽度、窄屏自动收起、移动端抽屉化）」三栏布局，核心线框原型如下：

```text
+-------------------+-----------------------------------------------+------------------------+
| 左侧边栏 72~292px |               中间主画布（自适应）             |  AI 助手 320~680px      |
|                   |                                               |                        |
| [+ 新建旅行规划]  |  [Hero 封面：目的地 · 日期 · 版本▾ · 导出▾]   | AI 旅行助手  [基于 v2] |
|                   |                                               |                        |
| 长期记忆画像      |  [行程周期] [预算执行率] [反思终评] [出行画像] |  用户：Day 2 下午换室内 |
| [不吃辣][慢节奏]  |  [当季气候与出行贴士：默认单行，点击展开全文] |  AI：已微调，生成 v3   |
| [+ 新增偏好]      |                                               |  [检测到偏好：室内展馆] |
|                   |  [逐日时间轴][预算分析][AI反思报告][来源][地图]|  [存入长期记忆][暂不]  |
| 历史行程库        |  -------------------------------------------  |                        |
| • 成都 4 日 (当前) |  Day 1  12-20 周日 · 老城烟火与蜀汉历史 ¥880  |  [引用条：Day 1 · 武侯祠]|
| • 京都 5 日       |  +------------------+  09:30-12:00  ¥50        |  [快捷：停车/开放/预约] |
| • 青岛 3 日       |  |  活动实景大图    |  武侯祠博物馆          |                        |
|                   |  |  点击打开灯箱    |  片区 / 类别 / 描述    |  [只读咨询 · 未改行程] |
| [Live/Mock ⚙设置] |  +------------------+  交通贴士 / 雨天备选   |  [输入框：提问或微调]  |
|                   |  [问问这一站] [地图定位]                      |                        |
+-------------------+-----------------------------------------------+------------------------+
```

主画布 5 大视图设计要点：
* **逐日时间轴**：顶部日期筛选胶囊；每日一体式日程面板（容器宽度 ≤ 600px 自动由左图右文切换为上图下文 16:9）；点击活动实景图弹出支持左右键切换与 Esc 关闭的**图片灯箱**；
* **预算分析**：预算结余/超支横幅 + Chart.js 分类环形图 + 每日花费柱状图与日均预算参考线；
* **AI 反思报告**：首轮与终轮评分对比、四维评分条、规则硬校验结果与修正指令明细；
* **调研来源**：四维调研覆盖说明与可点击跳转的原始出处卡片；
* **路线地图**：Leaflet 分色轨迹、超距 18 km 红色虚线告警、节点顺序面板与时间轴双向定位。

### 3.13 多格式结果导出（精准时段 ICS、Markdown 与打印 PDF）

拟在 `backend/services/exporter.py` 与前端导出层实现三类输出：
1. **精准时段 `.ics` 日历**：直接遍历结构化 JSON 的 `date` 与 `time_slot`（正则兼容 `09:30 - 12:00`、`09:30~12:00`、`09:30 至 12:00`），为每项活动生成独立 `VEVENT`（含 `UID`、精准 `DTSTART/DTEND`、`SUMMARY`、`LOCATION` 与包含费用/交通/备选的 `DESCRIPTION`）；若活动无明确小时段，则按 RFC 5545 规范设为全天事件且 `DTEND = date + 1 day`，并做好 `\ ; , \n` 字符转义。
2. **Markdown 攻略手册**：生成包含标题、元数据、预算构成表、逐日活动与住宿明细以及调研来源链接的 `.md` 文档。
3. **打印 / PDF 导出**：打印前自动切回时间轴、清空天数筛选并展开天气贴士，通过 `@media print` 样式隐藏左右边栏、操作按钮与拖动手柄，并设置 `break-inside: avoid` 防止日程卡片跨页断裂。

### 3.14 Live / Mock 双模式与前后端解耦

* **配置持久化**：运行模式（默认 `live`）、后端 API 地址与 `DeepSeek API Key` 保存在浏览器 `localStorage`，请求头自动透传 `X-DeepSeek-API-Key`（后端亦支持从 `.env` 读取）。
* **无网/无 Key 演示兜底**：前端内置与 `LiveApiService` 同构的 Mock 服务层，可按相同 6 步节奏模拟生成、反思日志、规则微调、偏好提炼与站点关键词问答，确保答辩演示不因网络抖动受阻。

---

## 4. 数据库表结构设计（SQLite）

后端 `database.py` 启动时自动初始化以下 7 张表：

| 表名 | 字段设计 | 职责说明 |
| :--- | :--- | :--- |
| `user_profiles` | `id (PK)`, `dietary_prefs`, `default_pace`, `interests_json`, `dislikes_json`, `updated_at` | 单用户（`id=1`）长期记忆画像 |
| `trips` | `id (PK)`, `title`, `destination`, `start_date`, `num_days`, `budget_limit`, `constraints_json`, `research_sources_json`, `current_version`, `created_at` | 行程主表、原始 8 维需求约束与调研来源 |
| `itinerary_versions` | `id (PK AI)`, `trip_id`, `version_num`, `itinerary_json`, `critique_logs_json`, `change_summary`, `created_at`（`UNIQUE(trip_id, version_num)`） | 行程版本栈与对应反思评审日志 |
| `chat_messages` | `id (PK AI)`, `trip_id`, `role`, `content`, `related_version`, `created_at` | 多轮局部微调对话历史 |
| `place_qa_messages` | `id (PK AI)`, `trip_id`, `version_num`, `day`, `activity_index`, `activity_name`, `question`, `answer`, `sources_json`, `created_at` | 单站只读咨询独立存储表，按站点与版本隔离线程 |
| `image_cache` | `query_key (PK)`, `image_url`, `local_path`, `created_at` | Wikimedia 实景图本地镜像缓存索引（仅下载成功时写入） |
| `geo_cache` | `query_key (PK)`, `lat`, `lng`, `source`, `updated_at` | 地理编码缓存（区分城市中心 `city2:*` 与活动 `act:*`） |

---

## 5. 多智能体核心提示词规范（Prompt Spec）

编码阶段将按以下提示词规范分别落入各 Agent 模块，确保输出格式、字数、搜索行为与职责护栏严格受控：

| 提示词标识 | 规划落点模块 | 核心约束要点 |
| :--- | :--- | :--- |
| 四维调研提示词 | `agents/researcher.py` | 强制调用 `deepseek_web_search` 覆盖票务预约、餐饮人均、住宿片区、当季气候与避坑，结合长期记忆输出中文精炼摘要 |
| 初稿生成系统提示词 | `agents/planner.py` | 强制遵守天数连续、预算 5% 浮动内、同片区聚类、长期记忆禁忌、室外备选方案与纯 JSON 输出 |
| 文案长度约束 `WORDING_RULES` | `agents/planner.py` | 限制 `weather_and_tips` 60~80 字、`description` 25~40 字、`transport_tip` 与 `backup_plan` 各 ≤ 25 字 |
| 配图检索词约束 `IMAGE_QUERY_RULES` | `agents/planner.py` | `cover_image_query` 限 2~3 个英文地标实词（禁用景深/时间修饰词）；`image_query` 限 2~4 词具体景点或菜系名 |
| JSON 契约模板 `SCHEMA_HINT` | `agents/planner.py` | 显式定义顶层预算、封面词、每日主题/住宿及活动分类枚举（`culture/sightseeing/dining/leisure/nature/transport/shopping`） |
| 定向修正提示词 | `agents/planner.py` | 优先修复规则违规项与 Critic 缺陷，保持其余合理日程稳定 |
| 多轮微调与意图判定提示词 | `agents/planner.py` | 先判定是否属于行程调整；无关问题或模糊指令置 `is_itinerary_change=false` 并原样返回 JSON；有效微调仅改目标节点、摘要限 40 字 |
| Critic 四维评审提示词 | `agents/critic.py` | 结合规则违规清单，按顺路度、节奏、偏好、实用四维打分（1~10 分），输出问题列表与可执行修改指令 |
| 长期偏好提炼提示词 | `agents/memory_extractor.py` | 识别单句发言中可跨会话复用的通用偏好，输出 `{field, value, reason}` 候选数组，无则返空 |
| 地点只读咨询提示词 | `agents/place_qa.py` | 仅答单站实用细节，禁止改行程或声称修改安排，优先联网核实、查不到则明示未核实，限 200 字以内 |
| JSON 解析纠错提示词 | `agents/llm_client.py` | 当 `parse_json_object` 或 Pydantic 校验失败时，将具体异常信息回传模型要求仅输出合法 JSON 重试 |

---

## 6. 测试计划、验收标准与演示预置方案

### 6.1 自动化测试套件规划

拟在 `backend/tests/` 下建立 4 个 `pytest` 自动化测试套件，通过 Monkeypatch 隔离外部大模型调用实现快速回归，并覆盖地理与配图核心边界：

| 规划测试文件 | 拟覆盖核心场景 |
| :--- | :--- |
| `tests/test_api_e2e.py` | 长期画像 CRUD、SSE 完整生成闭环（含双层反思修正与配图）、微调递增版本与记忆候选、无关发言不建新版本、一键回退、精准 ICS/MD 导出、缺 Key 优雅 SSE error 返回 |
| `tests/test_place_qa.py` | 只读咨询绝不修改行程/版本/对话/调研来源、越界改行程指令不落版本、多站点多版本线程隔离、非法参数不调模型、上游失败返回 502 且不落库、缺 Key 返回 503、级联删除清理 |
| `tests/test_geo_resolver.py` | Photon 故障独立熔断并降级 Nominatim、城市中心优先 Nominatim 与旧缓存隔离、防跨省飞线剔除同名外地点、双源偏差时聚簇兜底、Nominatim 1.1s 限流节拍 |
| `tests/test_image_resolver.py` | 查询词去括号/停用词清洗、降级检索阶梯、候选图脏图过滤与横图打分、中英文语种路由、兜底图不写缓存与命中镜像缓存复用、真实城市横图召回 |

### 6.2 核心功能验收测试用例表

| 编号 | 验收场景 | 测试输入 / 操作 | 预期验收标准 |
| :--- | :--- | :--- | :--- |
| **TC-01** | 双层反思与自纠错闭环 | 设定紧凑预算或跨区需求发起行程生成 | Round 1 规则硬校验或 Critic 发现超支/跨区问题，自动触发定向修正与二次评审；前端反思报告清晰展示提分与问题修复 |
| **TC-02** | 长期记忆注入与自动提炼 | 预置“不吃辣”等画像并生成行程；微调时表达“以后不早起” | 生成文案主动避开忌口；微调后弹出候选偏好卡片，确认后持久化至 SQLite 并回显到侧边栏 |
| **TC-03** | 多轮微调、越界保护与回退 | 先发一条局部改行程指令，再发一条无关问题（如写代码），最后回退至 v1 | 有效微调递增版本至 v2；无关问题被礼貌拒答且版本号保持 v2 不变；点击回退后主画布恢复 v1 且历史栈保留 |
| **TC-04** | 单站细节只读咨询 | 点击活动卡片「问问这一站」询问停车/预约，并尝试在该模式要求改时间 | 正常回答单站细节并附带联网来源；改行程请求被拒答并引导至常规微调；`itinerary_changed=false` 且行程数据零变动 |
| **TC-05** | 地理编码与路线地图校验 | 生成多日行程后切换「路线地图」Tab，并测试时间轴定位跳转 | 站点准确落点城市片区无跨省飞线，显示每日累计公里数；单段 > 18 km 触发红色虚线告警；支持地图与时间轴互跳 |
| **TC-06** | 动态实景配图与离线兜底 | 生成未预置城市行程，并模拟外网受限或断网刷新 | 联网命中 Wikimedia 横图后下载至 `static/img_cache/` 并在二次访问秒开；受限或断网时优雅降级本地兜底图，页面零裂图 |
| **TC-07** | 精准时段导出与打印 | 导出 `.ics` 导入系统日历；导出 `.md`；触发打印 PDF | 日历精准落入目标出发日期与具体小时段且中文无乱码；Markdown 层次清晰；打印预览自动隐藏侧栏与按钮 |
| **TC-08** | 异常容错与离线演示 | 不填 API Key 触发生成；切换 Mock 模式走完全流程 | Live 模式缺 Key 通过 SSE `error` 或 503 友好提示而不崩溃；Mock 模式可完整演示全部交互链路 |

### 6.3 演示数据初始化规划

拟编写 `backend/seed_demo.py` 与 `start_backend.ps1` 一键启动脚本：首次启动时自动创建虚拟环境、安装依赖，并向 SQLite 写入 3 条高保真预置行程（成都 4 日含 v1→v2 与 7.4→9.1 反思跃升、京都 5 日、青岛 3 日），且检查历史种子若缺少坐标则自动重建补齐，不干扰用户后续自建行程。

---

## 7. 开发排期与风险预案

### 7.1 分阶段实施计划（单人一周编码 + 验收）

* **Day 1（后端地基与调研）**：搭建目录结构，实现 `config.py`、`schemas.py`、`database.py`（7 张表）、`llm_client.py` 与 `researcher.py`。
* **Day 2（核心多智能体闭环）**：实现 `planner.py`、`critic.py`（规则硬校验 + 四维软评审）、`memory_extractor.py` 与 `orchestrator.py` 的 SSE 状态流。
* **Day 3（工具扩展与单站咨询）**：实现 `geo_resolver.py`（坐标缓存/防飞线/Haversine）、`image_resolver.py`（Wikimedia 检索/本地镜像/兜底）与 `place_qa.py` 只读旁路，并将其接入编排器。
* **Day 4（导出服务与后端自动化测试）**：实现 `exporter.py`（精准 ICS/MD）、`seed_demo.py`、`start_backend.ps1`，并完成 4 个 `pytest` 测试套件的编写与验证。
* **Day 5（三栏工作台与可视化视图）**：完成单文件前端工作台的响应式布局、新建表单、SSE 六步进度遮罩、逐日时间轴、图片灯箱、Chart.js 预算图表、反思报告与 Leaflet 路线地图。
* **Day 6（双层记忆、单站咨询与联调）**：联调左侧长期画像管理、右侧多轮微调与候选记忆确认卡、站点引用只读咨询、版本预览与一键回退，同步完善 Mock 演示层与 TS 契约层。
* **Day 7（端到端验收与答辩预热）**：逐项跑通 TC-01 ~ TC-08 验收用例，实测真实城市行程并预热本地图片与坐标缓存，整理最终验收文档与 5 分钟演示脚本。

### 7.2 已知设计边界与风险预案

| 潜在风险 / 边界 | 应对预案与后续扩展规划 |
| :--- | :--- |
| **公网工具限流或离线** | Wikimedia 与 Photon/Nominatim 均为公网免费接口，拟内置超时、重试、独立熔断、本地缓存与静态兜底图，确保网络受限时仅降级视觉或坐标展示、绝不中断主流程 |
| **前端工程化扩展** | 初版采用单文件零构建 HTML 以保障研发效率与展示完成度，同时维护 `frontend/src/types/travel.ts` 与 `api/client.ts` 契约文件，后续可平滑迁移至 React + Vite 构建 |
| **单用户与微调增量能力** | 当前聚焦课程场景，采用 `user_profiles(id=1)` 单用户模型；微调默认沿用旧版反思日志且服务端暂不推送逐 token 增量（前端以打字机动画优化阅读体验），同时在 Schema 与客户端中预留 `modified_activity_keys` 高亮与增量 `token` 事件扩展位 |
| **本地访问跨域与托管** | 开发阶段支持浏览器直接打开前端文件并由 FastAPI 放行 CORS 联调，后续亦可按需在 `main.py` 根路径直接托管前端页面实现单地址访问 |