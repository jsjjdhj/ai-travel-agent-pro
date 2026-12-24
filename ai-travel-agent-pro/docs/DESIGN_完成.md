# AI Travel Agent Pro 二次开发设计文档

> **基线**：[`local_travel_agent.py`](../../local_travel_agent.py)（Streamlit + Agno + Ollama `llama3.2` + SerpAPI 单页行程生成器）  
> **当前实现**：FastAPI 后端 + SQLite 持久化 + DeepSeek `deepseek-flash`（内置 `deepseek_web_search`）+ 单文件现代前端工作台  
> **文档状态**：按当前代码实际实现重写（2026-12-21），与早先“初稿”不同之处见 [3.12 与初稿差异说明](#312-现代前端工作台与初稿差异说明)。  
> **核验方式**：源码逐行核对 + 本地 FastAPI（`127.0.0.1:8000`）实测 + SQLite 现存数据 + `pytest` 自动化测试。

---

## 1. 基线系统拆解与新增功能总览

### 1.1 基线 `local_travel_agent.py` 的结构

| 位置 | 基线实现 | 关键特征 |
| :--- | :--- | :--- |
| [L12-L59](../../local_travel_agent.py#L12-L59) | `generate_ics_content()` | 正则 `Day (\d+)[:\s]+(.*?)(?=Day \d+|$)` 切分纯文本；每天一个全天事件，`dtstart == dtend` |
| [L63-L71](../../local_travel_agent.py#L63-L71) | Streamlit 标题与 SerpAPI Key 输入 | 密钥未填时整个页面不可用；`st.session_state.itinerary` 临时缓存 |
| [L74-L93](../../local_travel_agent.py#L74-L93) | Agno `Researcher` Agent | Ollama `llama3.2` + `SerpApiTools`，仅 3 条泛化搜索词 |
| [L94-L113](../../local_travel_agent.py#L94-L113) | Agno `Planner` Agent | 基于调研结果输出无结构自由文本 |
| [L116-L140](../../local_travel_agent.py#L116-L140) | 输入与同步生成 | 仅「目的地 + 天数」；点击按钮后同步阻塞 `Researcher → Planner` |
| [L143-L154](../../local_travel_agent.py#L143-L154) | `.ics` 下载按钮 | 默认从生成当天开始排期；中文“第 1 天”无法被 `Day \d+` 匹配 |

基线核心代码节选：

```python
# local_travel_agent.py L31-L57（节选）
day_pattern = re.compile(r'Day (\d+)[:\s]+(.*?)(?=Day \d+|$)', re.DOTALL)
days = day_pattern.findall(plan_text)

if not days:
    event = Event()
    event.add('summary', "Travel Itinerary")
    event.add('dtstart', start_date.date())
    event.add('dtend', start_date.date())          # 与 dtstart 相同，部分日历兼容性差
else:
    for day_num, day_content in days:
        event.add('summary', f"Day {day_num} Itinerary")
        event.add('dtstart', current_date.date())
        event.add('dtend', current_date.date())    # 仍为全天且 DTEND == DTSTART
```

```python
# local_travel_agent.py L124-L140（节选）
research_results = researcher.run(f"Research {destination} for a {num_days} day trip", stream=False)
response = planner.run(prompt, stream=False)
st.session_state.itinerary = response.content   # 刷新即丢失，无历史、无版本
```

### 1.2 基线痛点与新增功能映射

| 方向 | 基线局限 | 本次新增能力 | 主要落点 |
| :--- | :--- | :--- | :--- |
| 规划输入 | 只有目的地、天数 | 8 维结构化需求（日期、预算、人群、节奏、兴趣、补充说明等） | [TripRequest](../backend/schemas.py#L108-L116)、[新建表单](../frontend/ai_travel_agent_pro_ai_new.html#L1818-L1910) |
| 规划数据 | 自由文本，难统计、难渲染 | 全系统以 `ItineraryData` JSON 为数据总线 | [schemas.py](../backend/schemas.py#L16-L65)、[SCHEMA_HINT](../backend/agents/planner.py#L30-L66) |
| 联网调研 | 3 条泛化搜索词，仅返回 10 条摘要 | 四维定向调研（开放时间/票务、餐饮人均、住宿片区、当季气候与避坑）+ 来源溯源 | [researcher.py](../backend/agents/researcher.py#L43-L88) |
| 输出稳定性 | 无结构、无校验 | JSON 模式 + Markdown 代码块剥离 + Pydantic 校验 + 带报错重试 | [llm_client.py](../backend/agents/llm_client.py#L23-L87)、[planner.py](../backend/agents/planner.py#L82-L102) |
| 质量闭环 | 单向生成即终点 | Python 规则硬校验 + Critic 四维软评审 + 最多 2 轮定向修正 | [critic.py](../backend/agents/critic.py#L28-L229)、[orchestrator.py](../backend/agents/orchestrator.py#L137-L244) |
| 短期记忆 | 刷新丢失、不能改已有行程 | 多轮对话局部微调、意图越界保护、版本栈、历史版本预览与一键回退 | [planner.py](../backend/agents/planner.py#L208-L318)、[database.py](../backend/database.py#L263-L296)、[前端版本栈](../frontend/ai_travel_agent_pro_ai_new.html#L3970-L3977) |
| 长期记忆 | 无用户画像 | SQLite `user_profiles` + 偏好自动提炼候选 + 用户确认入库 | [memory_extractor.py](../backend/agents/memory_extractor.py#L25-L56)、[profile 接口](../backend/main.py#L48-L55) |
| 地点咨询 | 无 | 针对单站的可选只读问答，独立表、绝不改行程 | [place_qa.py](../backend/agents/place_qa.py#L15-L134)、[ask_place_question](../backend/agents/orchestrator.py#L460-L528) |
| 地图与路线 | 无 | 坐标解析（Photon/Nominatim）+ 缓存 + 防飞线 + Haversine 路线校验 + Leaflet 轨迹地图 | [geo_resolver.py](../backend/services/geo_resolver.py#L377-L438)、[地图 Tab](../frontend/ai_travel_agent_pro_ai_new.html#L4832-L4936) |
| 配图 | 无 | Wikimedia 实景检索 + 查询词清洗 + 候选打分 + 本地镜像缓存 + 分类兜底 | [image_resolver.py](../backend/services/image_resolver.py#L687-L772) |
| 交互与进度 | Streamlit 同步转圈 | SSE 流式 6 步进度遮罩 + 三栏现代工作台 | [orchestrator.py](../backend/agents/orchestrator.py#L46-L322)、[前端 SSE](../frontend/ai_travel_agent_pro_ai_new.html#L6001-L6208) |
| 导出 | 仅全天 `.ics`，中文标题匹配失败 | 精准时段 `.ics` + Markdown 攻略 + 打印/PDF 样式 | [exporter.py](../backend/services/exporter.py#L22-L104) |
| 演示与容错 | 无 Key 即不可用 | Live / Mock 双模式、前后端完整解耦、异常统一提示 | [Live 服务层](../frontend/ai_travel_agent_pro_ai_new.html#L3094-L3220)、[Mock 服务层](../frontend/ai_travel_agent_pro_ai_new.html#L2565-L2737) |
| 回归保障 | 无 | 4 个 pytest 套件覆盖闭环、地点咨询、地理与配图 | [tests/](../backend/tests) |

---

## 2. 当前总体架构

### 2.1 技术栈与实际形态

| 层 | 当前实际实现 | 说明 |
| :--- | :--- | :--- |
| 后端 | Python 3.13 / FastAPI / Pydantic v2 / OpenAI SDK | [requirements.txt](../backend/requirements.txt) 含 `fastapi`、`uvicorn`、`pydantic`、`openai`、`icalendar`、`python-dotenv`、`httpx`、`pytest` |
| 模型 | DeepSeek `deepseek-flash`，服务端工具 `deepseek_web_search` | 模型与 Base URL 可在 [config.py](../backend/config.py#L24-L28) / `.env` 配置 |
| 持久化 | SQLite 单文件 `backend/travel_agent.db` | 7 张表，全部通过标准库 `sqlite3` 封装 |
| 前端运行时 | **单文件 HTML**：[ai_travel_agent_pro_ai_new.html](../frontend/ai_travel_agent_pro_ai_new.html)（6219 行） | Tailwind CDN + Chart.js CDN + Leaflet 1.9.4 CDN + 内联图标与全部业务脚本 |
| 前端 TS 契约层 | [src/types/travel.ts](../frontend/src/types/travel.ts)、[src/api/client.ts](../frontend/src/api/client.ts) | 与后端 schema 对齐的类型与 SSE 客户端封装；`src/App.tsx` 与 `src/components/*.tsx` 目前是占位注释，尚未接入 Vite 构建 |
| 静态资源 | `frontend/assets/`（封面、分类兜底图）；`backend/static/img_cache/`（实景图镜像） | 后端在 [main.py L37-L40](../backend/main.py#L37-L40) 同时挂载 `/static` 与 `/assets` |

> **重要事实**：当前可运行的成品前端是 `frontend/ai_travel_agent_pro_ai_new.html`，并非 React 构建产物。早先设计初稿中的 React 18 + Vite + recharts 方案只保留了类型与客户端封装骨架；真正交付的三栏工作台、图表、地图、SSE 进度、灯箱等全部内联在上述 HTML 中。

### 2.2 分层架构图

```mermaid
flowchart TB
    subgraph FE["前端工作台（单文件 HTML，Live/Mock 双模式）"]
        SB["左侧边栏：长期记忆标签 + 历史行程"]
        CC["中间画布：Hero / KPI / 5 个 Tab"]
        RP["右侧 AI 助手：多轮微调 + 站点只读咨询"]
        SS["SSE 六步进度遮罩 + 灯箱 + 弹窗"]
    end

    subgraph BE["FastAPI 服务层"]
        API["REST 路由 / SSE 网关（main.py）"]
        ORC["编排器 orchestrator.py"]
        EXP["导出 exporter.py"]
        GEO["地理编码 geo_resolver.py"]
        IMG["配图 image_resolver.py"]
    end

    subgraph AG["Agent 层（DeepSeek Flash）"]
        RS["Researcher 四维联网调研"]
        PL["Planner 初稿 / 修正 / 微调"]
        CR["Critic 规则 + 四维评审"]
        ME["Memory Extractor 偏好提炼"]
        PQ["Place QA 地点只读咨询"]
    end

    subgraph DB["SQLite（travel_agent.db）"]
        T1["user_profiles"]
        T2["trips"]
        T3["itinerary_versions"]
        T4["chat_messages"]
        T5["place_qa_messages"]
        T6["image_cache"]
        T7["geo_cache"]
    end

    FE <-->|"REST + SSE；X-DeepSeek-API-Key 可选透传"| API
    API --> ORC
    API --> EXP
    ORC --> RS & PL & CR & ME & PQ
    ORC --> GEO & IMG
    ORC <--> DB
    API <--> DB
```

### 2.3 关键目录与职责

```text
ai_travel_agent/
├── local_travel_agent.py                 # 对比基线（Streamlit + Ollama + SerpAPI）
└── ai-travel-agent-pro/
    ├── start_backend.ps1                 # 建虚拟环境、装依赖、种子数据、启动服务
    ├── docs/DESIGN.md                    # 本文档
    ├── backend/
    │   ├── main.py                       # 路由、CORS、静态挂载、导出、地点咨询接口
    │   ├── config.py                     # 路径、DB、模型、CORS、配图并发参数
    │   ├── schemas.py                    # Pydantic v2 全量数据契约
    │   ├── database.py                   # 7 张表初始化与 CRUD
    │   ├── seed_demo.py                  # 3 条演示行程（成都/京都/青岛）
    │   ├── agents/
    │   │   ├── llm_client.py             # DeepSeek 客户端、JSON 解析、失败重试
    │   │   ├── researcher.py             # 四维调研 + url_citation 提取
    │   │   ├── planner.py                # 初稿、定向修正、多轮微调
    │   │   ├── critic.py                 # 规则硬校验 + 四维评审
    │   │   ├── memory_extractor.py       # 长期偏好候选提炼
    │   │   ├── place_qa.py               # 地点细节只读咨询
    │   │   └── orchestrator.py           # SSE 编排、地点咨询编排
    │   ├── services/
    │   │   ├── exporter.py               # RFC 5545 精准时段 ICS + Markdown
    │   │   ├── geo_resolver.py           # 坐标解析/缓存/防飞线/距离
    │   │   └── image_resolver.py         # Wikimedia 检索/下载/缓存/兜底
    │   ├── tests/                        # 4 个 pytest 套件
    │   └── static/img_cache/             # 配图本地镜像（运行时生成）
    └── frontend/
        ├── ai_travel_agent_pro_ai_new.html   # 实际运行的单文件工作台
        ├── assets/                           # 本地封面与分类兜底图
        └── src/                              # TS 类型/客户端契约与 React 占位骨架
```

### 2.4 接口契约

| 接口 | 方法 | 处理函数 | 说明 |
| :--- | :--- | :--- | :--- |
| `/api/health` | GET | [main.py L43-L45](../backend/main.py#L43-L45) | 健康检查 |
| `/api/profile` | GET / PUT | [main.py L48-L55](../backend/main.py#L48-L55) | 读取 / 局部更新长期画像（单用户 `id=1`） |
| `/api/trips` | GET | [main.py L58-L60](../backend/main.py#L58-L60) | 历史行程摘要列表（倒序） |
| `/api/trips/generate` | POST（SSE） | [main.py L63-L76](../backend/main.py#L63-L76) | 结构化需求 → 调研 → 初稿 → 反思闭环 → 配图 → 落盘 |
| `/api/trips/{id}` | GET / DELETE | [main.py L79-L91](../backend/main.py#L79-L91) | 行程详情（含版本栈、反思日志、对话、地点问答）/ 级联删除 |
| `/api/trips/{id}/refine` | POST（SSE） | [main.py L94-L108](../backend/main.py#L94-L108) | 多轮局部微调；无改动不产生新版本 |
| `/api/trips/{id}/place-qa` | POST | [main.py L111-L128](../backend/main.py#L111-L128) | 单站只读咨询；`LookupError→404`、`ValueError→503`、其他 `→502` |
| `/api/trips/{id}/rollback/{n}` | POST | [main.py L131-L146](../backend/main.py#L131-L146) | 将 `trips.current_version` 指向历史版本 |
| `/api/trips/{id}/export?format=ics\|md` | GET | [main.py L149-L170](../backend/main.py#L149-L170) | 下载 ICS / Markdown，支持中文文件名 `filename*=UTF-8''` |

**生成 SSE 事件序列**（[orchestrator.py L46-L322](../backend/agents/orchestrator.py#L46-L322)）：

```text
step(memory) → step(researching) → sources → step(planning) → draft
→ step(geocoding) → step(critiquing) → critique
   ├─ 通过 → step(critiquing done) → step(revising done)
   └─ 不通过且未满 2 轮 → step(revising) → revise → step(geocoding) → 回到 critiquing
→ step(enriching_images) → step(saving) → final(trip_id, version_num, trip)
异常路径：error(message)
```

**微调 SSE 事件序列**（[orchestrator.py L325-L439](../backend/agents/orchestrator.py#L325-L439)）：`step(refining)` → 若未改动直接 `final(is_itinerary_change=false)`；若改动则 `step(geocoding)` → `step(refining done)` → `final(version_num=new, change_summary, assistant_reply, itinerary, suggested_memories)`。

---

## 3. 新增功能逐项详解

### 3.1 结构化出行需求与 JSON 数据总线

#### 对比基线
基线只有 `destination` 与 `num_days` 两个输入，输出为纯文本，前端无法精确统计预算或做结构化渲染（[local_travel_agent.py L116-L117](../../local_travel_agent.py#L116-L117)）。

#### 怎么完成
1. 后端定义 `TripRequest`，前端新建表单收集 8 个字段（目的地、出发日期、天数、预算、同行人群、节奏、兴趣多选、补充要求）。
2. 所有 Agent 统一输出/接收 `ItineraryData` / `CritiqueReport`，前端直接按字段渲染。
3. 表单提交前弹出长期记忆预览，明确告知将注入哪些偏好。

```python
# backend/schemas.py L108-L116
class TripRequest(BaseModel):
    destination: str
    start_date: str
    num_days: int = Field(default=3, ge=1, le=30)
    budget_limit: float = 3000
    travelers: str = "朋友"
    pace: str = "适中"
    interests: List[str] = Field(default_factory=list)
    special_notes: str = ""
```

```python
# backend/schemas.py L54-L65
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

- 数据模型：[schemas.py L16-L65](../backend/schemas.py#L16-L65)
- 前端表单标记：[HTML L1830-L1908](../frontend/ai_travel_agent_pro_ai_new.html#L1830-L1908)
- 前端表单收集与提交：[HTML L6001-L6012](../frontend/ai_travel_agent_pro_ai_new.html#L6001-L6012)
- 选项常量（同行 5 种、节奏 3 种、兴趣 7 个）：[HTML L5944-L5956](../frontend/ai_travel_agent_pro_ai_new.html#L5944-L5956)

#### 当前效果
- 新建表单可完整收集并提交全部 8 个字段；`num_days` 后端限制 1~30，前端滑块 1~10。
- 数据库中 6 条行程均带完整 `constraints_json`，前端回显 `travelers/pace/interests`（[normalizeTripDetail L2942-L3003](../frontend/ai_travel_agent_pro_ai_new.html#L2942-L3003)）。
- 现有的成都、京都、青岛、东京、台州行程均以结构化 JSON 存储，预算、时间轴、地图和导出共享同一数据源。

---

### 3.2 四维定向联网调研（Researcher 升级）

#### 对比基线
基线使用 Agno `Researcher` + Ollama + SerpAPI，提示词只要求生成 3 条搜索词并返回 10 条结果（[local_travel_agent.py L85-L90](../../local_travel_agent.py#L85-L90)），没有覆盖当季气候与避坑，也没有注入用户长期偏好。

#### 怎么完成
- 改为 DeepSeek `deepseek_web_search` 服务端联网工具，提示词强制覆盖 4 个维度。
- 将用户结构化需求 + 长期画像一起拼接进用户提示词。
- 兼容降级：部分兼容网关不支持 server tool 时回退到普通对话；随后从 `annotations.url_citation` 去重提取来源。
- 来源通过 SSE `sources` 事件推给前端，并在「调研来源」Tab 展示。

**系统提示词**（[researcher.py L54-L61](../backend/agents/researcher.py#L54-L61)）：

```text
你是资深旅行调研员。请务必使用 deepseek_web_search 联网检索，覆盖以下四个维度：
1) 核心景点最新开放时间、预约要求与参考票价；
2) 当地特色餐饮与人均消费区间；
3) 交通便利的住宿片区与参考价位；
4) 出发月份气候特征、穿搭建议与常见避坑提示。
输出精炼、可执行的中文调研摘要，并保留引用来源。
```

**用户提示词**（[researcher.py L62-L70](../backend/agents/researcher.py#L62-L70)）：

```text
目的地：{req.destination}
出发日期：{req.start_date}，共 {req.num_days} 天
预算上限：¥{req.budget_limit}
同行人群：{req.travelers}，节奏：{req.pace}
兴趣标签：{'、'.join(req.interests) or '无'}
用户长期记忆：{memory_text}
补充要求：{req.special_notes or '无'}
请完成四维定向联网调研并输出摘要。
```

```python
# backend/agents/researcher.py L77-L87（节选）
try:
    response = call_chat(client, messages, temperature=0.3, tools=[{"type": "deepseek_web_search"}])
except Exception:
    response = call_chat(client, messages, temperature=0.3)
...
sources = _extract_sources(message)
return content, sources
```

- 来源提取 `_extract_sources`：[researcher.py L11-L40](../backend/agents/researcher.py#L11-L40)
- 编排 SSE 调用与推送：[orchestrator.py L69-L92](../backend/agents/orchestrator.py#L69-L92)
- 前端来源展示：[HTML L4441-L4452](../frontend/ai_travel_agent_pro_ai_new.html#L4441-L4452)、[来源 Tab 标记 L1667-L1691](../frontend/ai_travel_agent_pro_ai_new.html#L1667-L1691)

#### 当前效果
- 实测行程 `trip-4b88e75620b9` 已保存 **24 条** `research_sources`，前端「调研来源」Tab 可直接跳转原文。
- 联网不可用或被网关拒绝时会退回普通问答并返回兜底摘要，不会中断生成。
- 自动化测试 `test_api_e2e` 断言 SSE 必须包含 `sources` 事件，当前通过。

---

### 3.3 Planner 初稿生成：硬约束、文案长度与配图检索词约束

#### 对比基线
基线 Planner 提示词只要求“结构良好、信息丰富、注明事实”（[local_travel_agent.py L104-L111](../../local_travel_agent.py#L104-L111)），模型经常输出大段自由文本、跨区折返或超预算。

#### 怎么完成
1. **系统提示词硬约束**：天数/日期、预算 5% 浮动、同片区聚类、遵守长期记忆、室外活动备选方案、只输出 JSON。
2. **文案长度规则 `WORDING_RULES`**：限制 `weather_and_tips`、`description`、`transport_tip`、`backup_plan` 字数，避免文字墙。
3. **配图检索词规则 `IMAGE_QUERY_RULES`**：封面必须 2~3 个英文实词，活动必须简短实体名，供后续配图服务召回。
4. **统一解析与校验**：`call_json_model` 开启 `response_format={"type":"json_object"}`，剥离 Markdown 代码块；解析失败带报错重试；`_request_itinerary` 再做 Pydantic 校验，失败带校验错误重试 1 次。

**Planner 系统提示词**（[planner.py L156-L170](../backend/agents/planner.py#L156-L170)）：

```text
你是资深旅行规划师。请基于联网调研结果与用户长期记忆生成结构化行程初稿。
硬性要求：
1. days 数量必须等于 num_days，日期从 start_date 起连续；
2. estimated_total_cost 不得超过 budget_limit（允许最多 5% 浮动），budget_breakdown 各项之和应与总花费一致；
3. 同一天活动按同片区地理聚类，减少跨区折返；
4. 严格遵守用户长期记忆（忌口、雷区、节奏）；
5. 每个主要室外活动提供具体的 backup_plan；
6. 只输出一个合法 JSON 对象，不要输出 Markdown 代码块。

文案长度硬约束（必须严格遵守，避免文字墙，任何字段都不得超长）：
- weather_and_tips：控制在 60~80 字以内，只写气温穿搭 + 1~2 条最关键的预约/避坑提醒；
- description：控制在 25~40 字以内，用一句话点出核心体验；
- transport_tip：控制在 25 字以内，只写交通方式与大致耗时，不要把门票政策塞进交通贴士；
- backup_plan：控制在 25 字以内，用一句话给出替代去处。

配图检索词硬约束（必须严格遵守，提升图片召回质量）：
- cover_image_query：必须是 2~3 个英文单词的城市名或核心地标名（如 "Tokyo Station"、
  "Copenhagen Nyhavn"、"Dali Erhai"），严禁输出长句，禁止包含 with、view、night、winter、
  summer、illumination、scenery、landscape、photo 等修饰词；
- image_query：必须是具体景点或菜系的简短实体名（2~4 词以内），不带括号、副标题或营销描述。

输出 JSON 结构（严格遵守字段名）：
{ ... 见下方 Schema 提示 ... }
```

**JSON Schema 提示 `SCHEMA_HINT`**（[planner.py L30-L66](../backend/agents/planner.py#L30-L66)）：

```json
{
  "trip_title": "目的地 + 天数 + 风格标题",
  "destination": "目的地",
  "start_date": "YYYY-MM-DD",
  "num_days": 3,
  "budget_limit": 3000,
  "estimated_total_cost": 2800,
  "cover_image_query": "2~3 个英文单词的城市名或核心地标名",
  "weather_and_tips": "当季气候与出行贴士",
  "budget_breakdown": {
    "accommodation": 1000, "dining": 800,
    "tickets_and_activities": 600, "local_transport": 400
  },
  "days": [
    {
      "day": 1,
      "date": "YYYY-MM-DD",
      "theme": "当日主题",
      "daily_cost": 800,
      "activities": [
        {
          "time_slot": "09:30 - 12:00",
          "name": "活动名称",
          "district": "片区",
          "category": "culture|sightseeing|dining|leisure|nature|transport|shopping 之一",
          "estimated_cost": 50,
          "transport_tip": "交通贴士",
          "description": "活动说明",
          "backup_plan": "雨天/排队备选方案",
          "image_query": "具体景点/菜系的简短实体名（2~4 词以内）"
        }
      ],
      "accommodation": {"name": "住宿名称", "area": "片区", "estimated_cost": 300}
    }
  ]
}
```

（代码中 `SCHEMA_HINT` 为带中文说明的模板文本，字段与此一致，见 [planner.py L30-L66](../backend/agents/planner.py#L30-L66)。）

**解析与校验重试**：

```python
# backend/agents/llm_client.py L67-L87（节选）
def call_json_model(client, system_prompt, user_prompt, temperature=0.3, retries=1):
    messages = [{"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}]
    for _ in range(retries + 1):
        try:
            response = call_chat(client, messages, temperature=temperature,
                                 response_format={"type": "json_object"})
            return parse_json_object(response.choices[0].message.content or "")
        except (ValueError, json.JSONDecodeError) as exc:
            messages.append({"role": "user",
                "content": f"上次输出无法通过解析或校验：{exc}。请严格只输出合法 JSON 对象，不要包含 Markdown 代码块。"})
    raise RuntimeError(f"模型 JSON 输出解析失败：{last_error}")
```

```python
# backend/agents/planner.py L88-L102
prompt = user_prompt
for _ in range(2):
    obj = call_json_model(client, system_prompt, prompt, temperature=temperature)
    candidate = obj.get("itinerary") if isinstance(obj.get("itinerary"), dict) else obj
    try:
        return ItineraryData.model_validate(candidate)
    except ValidationError as exc:
        prompt = user_prompt + "\n\n上次输出的 JSON 未通过 Pydantic 校验，请修正字段类型与必填项后重新输出完整 JSON：\n" + str(exc)[:1200]
raise RuntimeError(f"行程 JSON 校验失败：{last_error}")
```

- 初稿函数：[planner.py L150-L178](../backend/agents/planner.py#L150-L178)
- JSON 解析器：[llm_client.py L23-L41](../backend/agents/llm_client.py#L23-L41)
- 约束字段回填与图片/封面继承：[planner.py L105-L147](../backend/agents/planner.py#L105-L147)

#### 当前效果
- 所有行程都以合法 `ItineraryData` 落库；实测东京行程 8 个活动、字段完整。
- 文案长度约束生效后，前端时间轴不再出现大段“文字墙”，交通与雨天备选均为单行可读。
- 解析失败会自动带错误重试，极端情况下向上返回明确的 `error` 事件或 `RuntimeError`，不会让前端收到半截 JSON。

---

### 3.4 反思闭环：规则硬校验 + Critic 四维评审 + 定向修正

#### 对比基线
基线 `Researcher → Planner` 单向执行，生成即终点，没有任何预算、节奏、路线校验（[local_travel_agent.py L122-L140](../../local_travel_agent.py#L122-L140)）。

#### 怎么完成

**第一层：Python 确定性规则（[critic.py L28-L116](../backend/agents/critic.py#L28-L116)）**

| 规则 | 实现 |
| :--- | :--- |
| 天数 | `len(days) == num_days` |
| 日期连续 | 以 `start_date` 推算每日应有日期并比对 |
| 预算 | `estimated_total_cost <= budget_limit * 1.05` |
| 节奏 | `PACE_LIMITS = {"悠闲":3, "适中":4, "特种兵":6}`，逐日活动数上限 |
| 地理跨度 | 相邻有效坐标点 Haversine 直线距离 > 18 km 告警；单日累计 > 25 km（特种兵 35 km）告警；A→B→C 折返比 `(AB+BC)/AC > 2.2` 且两段均 > 4 km 告警 |

**第二层：Critic Agent 四维评审（[critic.py L141-L229](../backend/agents/critic.py#L141-L229)）**

系统提示词（[critic.py L162-L172](../backend/agents/critic.py#L162-L172)）：

```text
你是严格的旅行行程评审专家（Critic）。请从四个维度为行程打分（1~10 分，可保留 1 位小数）：
1) route_efficiency 路线顺路度：同一天是否频繁跨区折返；
2) pacing_balance 时间与体力节奏：时段是否重叠、是否适合同行人群；
3) preference_match 偏好与约束契合度：是否遵守长期记忆与用户要求；
4) practicality 内容实用性：交通衔接、预约提示与备选方案是否具体可落地。
只输出合法 JSON 对象，格式：
{"scores": {"route_efficiency": 8.5, "pacing_balance": 8.0, "preference_match": 9.0, "practicality": 8.5}, "overall_score": 8.5, "issues": ["问题1"], "revision_instructions": "修改指令"}
不要输出 Markdown 代码块。
```

用户输入包含：用户需求、长期记忆、规则校验结果、规则违规项、完整行程 JSON（[critic.py L183-L190](../backend/agents/critic.py#L183-L190)）。

通过判定（[critic.py L216-L217](../backend/agents/critic.py#L216-L217)）：

```python
min_score = min(scores.route_efficiency, scores.pacing_balance, scores.preference_match, scores.practicality)
passed = rule_passed and overall >= 8.0 and min_score >= 7.0
```

**修正循环（[orchestrator.py L137-L244](../backend/agents/orchestrator.py#L137-L244)）**：

```python
final = draft
round_num = 1
while True:
    report = await asyncio.to_thread(evaluate_itinerary, client, final, req, profile, round_num)
    critiques.append(report)
    yield _sse("critique", {"report": report.model_dump()})
    if report.passed:
        break
    if round_num >= 2:
        # 已达最大修正轮次，采用当前方案落盘
        break
    yield _sse("step", {"step": "revising", "status": "running", ...})
    final = await asyncio.to_thread(revise_itinerary, client, req, profile, final, report)
    final = await enrich_itinerary_coords(final)  # 修正后重算坐标与每日跨度
    round_num += 1
```

定向修正提示词要求“优先修复规则违规与 Critic 指出的问题，保持其他合理日程稳定”（[planner.py L188-L196](../backend/agents/planner.py#L188-L196)）。Critic 调用失败时使用 `_fallback_report` 给出保守分数并按规则违规继续驱动修正（[critic.py L119-L138](../backend/agents/critic.py#L119-L138)）。

**前端反思报告**（[HTML L4336-L4439](../frontend/ai_travel_agent_pro_ai_new.html#L4336-L4439)）：展示 Round 1→Round 2 分数跃升、四维评分对比条、每轮规则硬校验明细、问题清单与修正指令。

#### 当前效果
- 线上数据库 3 条真实生成记录均经历了修正闭环：`trip-4b88e75620b9` 6.6→8.4、`trip-8ab5abd21aed` 5.8→8.2、`trip-9212eeee0a05` 7.1→8.0；每条保存 2 份 `critique_logs`。
- 自动化测试 `test_tc01_tc03_tc04_tc06_full_lifecycle` 断言 SSE 中 `critique` 事件出现 2 次并最终通过，当前通过。
- 前端「AI 反思报告」页签与实际保存的日志完全对应；若首轮一次通过则显示“一次通过”。

---

### 3.5 短期记忆：多轮对话局部微调与意图越界保护

#### 对比基线
基线没有“修改已生成行程”的能力；`st.session_state.itinerary` 只保存单次输出（[local_travel_agent.py L67-L68](../../local_travel_agent.py#L67-L68)）。

#### 怎么完成
`refine_itinerary` 接收“当前行程 JSON + 用户长期画像 + 最近 6 条对话历史 + 本次指令”，要求模型先判定意图，再只改受影响节点，并返回 `is_itinerary_change / itinerary / change_summary / assistant_reply`。

**核心提示词**（[planner.py L222-L249](../backend/agents/planner.py#L222-L249)）：

```text
你是资深旅行规划师，只负责对“当前行程”做局部微调，不是通用问答助手。
【第一步：先判定意图】判断用户本次发言是否属于对现有行程的调整请求（涉及景点、时段、餐饮、住宿、交通、预算、节奏、天数、偏好等）。
【硬性约束，必须逐条遵守】
1. 若发言与行程调整无关（写代码、算法题、写文章、翻译、数学题、常识问答、闲聊、角色扮演等）：
   - is_itinerary_change 必须为 false；
   - itinerary 必须原样返回当前行程 JSON，任何字段都不得增删改（包括描述、顺序、标点）；
   - change_summary 必须为空字符串 ""；
   - assistant_reply 不得回答该无关问题本身（禁止给出代码、解题过程或知识讲解），只用一两句话说明“我只负责当前行程的调整，无法处理该请求”，并列出 2~3 个可调整的示例（如更换景点、调整时段、压缩预算）；
2. 若属于行程调整：is_itinerary_change 必须为 true，仅修改指令涉及的节点，禁止借机重写无关日期、活动或字段；
3. 若指令过于模糊、无法确定要改哪天或哪个节点（例如仅“帮我优化一下”且无方向），is_itinerary_change 必须为 false，itinerary 原样返回，并在 assistant_reply 中追问具体想改哪天/哪个节点；
4. change_summary 仅在 is_itinerary_change 为 true 时填写，须准确对应用户指令的实际改动，不超过 40 字；
5. 修改后仍满足天数、日期、预算与长期记忆约束；
6. 只输出一个合法 JSON 对象，结构为：
{"is_itinerary_change": true/false, "itinerary": 完整行程JSON, "change_summary": "简短改动摘要（无改动时为空字符串）", "assistant_reply": "给用户的友好中文回复"}
7. 不要输出 Markdown 代码块。
```

**二次校验兜底**（[planner.py L260-L314](../backend/agents/planner.py#L260-L314)）：
- `IsItineraryChange` 字符串兼容 `"true"/"1"/"yes"/"是"`；
- 即使模型声称有改动，只要 `new_itinerary.model_dump() == current.model_dump()` 也强制回退为当前行程，不产生新版本；
- 校验失败带报错重试一次；
- 保留原预算上限、封面与同名活动图片。

**编排落盘**（[orchestrator.py L325-L439](../backend/agents/orchestrator.py#L325-L439)）：

```python
new_itinerary, change_summary, assistant_reply, is_itinerary_change = await asyncio.to_thread(
    refine_itinerary, client, detail.itinerary, profile, detail.chat_messages, message
)
suggested = await asyncio.to_thread(extract_candidate_memories, client, message, profile) or []
db.add_chat_message(trip_id, "user", message, related_version=detail.current_version)
if not is_itinerary_change:
    db.add_chat_message(trip_id, "assistant", assistant_reply, related_version=None)
    yield _sse("final", {..., "is_itinerary_change": False, "change_summary": "",
                         "itinerary": detail.itinerary.model_dump(mode="json"), ...})
    return
new_itinerary = await enrich_itinerary_coords(new_itinerary)  # 仅补齐新增/缺失坐标并重算跨度
new_version = db.add_version(trip_id, new_itinerary, detail.critique_logs, change_summary)
db.add_chat_message(trip_id, "assistant", assistant_reply, related_version=new_version)
yield _sse("final", {..., "is_itinerary_change": True, "version_num": new_version, ...})
```

**前端处理**（[HTML L5780-L5939](../frontend/ai_travel_agent_pro_ai_new.html#L5780-L5939)）：
- 实时模式下读取 SSE `final`，仅当 `is_itinerary_change !== false` 才追加新版本并更新 `current_version`；
- 右侧对话气泡带“已生成 vX · 查看改动”，点击即可预览对应版本；
- 若未改动，版本号不变，助手消息不关联版本；
- 交互细节：Enter 发送、Shift+Enter 换行；回答以 `formatQaAnswerHtml` 渲染列表/加粗/代码；新回答以逐字“打字机”效果展示（`startStreamingReply`，[HTML L5153-L5217](../frontend/ai_travel_agent_pro_ai_new.html#L5153-L5217)）。

#### 当前效果
- 数据库中存在真实微调版本：`trip-8ab5abd21aed` v2，改动摘要为“将Day1三之丸尚藏馆特展改为日本桥·东京站一番街逛吃，所涉Day2东京国立博物馆改为上野阿美横丁市集，同步下调门票与总预算，其余行程不变。”
- 自动化测试 `test_refine_off_topic_keeps_version` 验证“帮我写个冒泡排序”不会生成新版本，且助手消息 `related_version=None`，当前通过。
- **已知边界**：微调后不会自动重跑 Critic（新版本沿用当前版本的 `critique_logs`）；后端 `VersionSummary.modified_activity_keys` 当前恒为空列表，因此 Live 模式下不会出现“已微调”高亮，Mock 模式会高亮；后端 `/refine` 当前只发送 `step` 与 `final`，不发送 `token` 增量，前端用打字机动画模拟流式阅读体验。

---

### 3.6 长期记忆：用户画像、自动注入与偏好提炼

#### 对比基线
基线没有任何跨会话用户偏好；每次都是全新一次性问答。

#### 怎么完成

**1. 数据层（[database.py L56-L180](../backend/database.py#L56-L180)）**

```sql
CREATE TABLE IF NOT EXISTS user_profiles (
    id INTEGER PRIMARY KEY,
    dietary_prefs TEXT DEFAULT '',
    default_pace TEXT DEFAULT '适中',
    interests_json TEXT DEFAULT '[]',
    dislikes_json TEXT DEFAULT '[]',
    updated_at TEXT
);
```

默认单用户 `id=1`，`update_profile` 支持局部字段更新（`exclude_unset=True`）。

**2. 多 Agent 注入**
- Researcher 注入饮食、兴趣、雷区（[researcher.py L45-L52](../backend/agents/researcher.py#L45-L52)）；
- Planner 初稿/修正/微调注入完整画像（[planner.py L69-L79](../backend/agents/planner.py#L69-L79)）；
- Critic 评审检查偏好契合度（[critic.py L151-L160](../backend/agents/critic.py#L151-L160)）；
- 生成 SSE 第一步即读取并提示当前注入内容（[orchestrator.py L49-L61](../backend/agents/orchestrator.py#L49-L61)）。

**3. 对话自动提炼（[memory_extractor.py L25-L56](../backend/agents/memory_extractor.py#L25-L56)）**

系统提示词：

```text
你是长期偏好提取器。请判断用户这句话中是否表达了可跨会话复用的长期旅行偏好，而不是仅针对本次行程的一次性修改。
只输出合法 JSON 对象：
{"memories": [{"field": "dietary_prefs|default_pace|interests|dislikes", "value": "简洁中文标签", "reason": "提取理由"}]}
如果没有可复用偏好，返回 {"memories": []}。不要输出 Markdown 代码块。
```

用户输入为“当前画像 JSON + 本次发言”；返回结果过滤非法 field、空 value、与现有画像重复的项。异常时静默返回空列表。

**4. 前端闭环**
- 左侧「长期记忆画像」展示标签、计数与新增按钮；可删除标签（[HTML L5653-L5690](../frontend/ai_travel_agent_pro_ai_new.html#L5653-L5690)）。
- 每次微调后，助手消息下方渲染候选偏好卡片，支持“存入长期记忆 / 暂不保存”（[HTML L5543-L5572](../frontend/ai_travel_agent_pro_ai_new.html#L5543-L5572)、[L5698-L5735](../frontend/ai_travel_agent_pro_ai_new.html#L5698-L5735)）。
- Live 模式下所有增删都会通过 `PUT /api/profile` 持久化；失败则回滚 UI 并提示（[HTML L3071-L3085](../frontend/ai_travel_agent_pro_ai_new.html#L3071-L3085)）。
- Live 初始化时 `GET /api/profile` 恢复到标签 UI（[profileToUi / uiToProfileUpdate](../frontend/ai_travel_agent_pro_ai_new.html#L3023-L3050)）。

#### 当前效果
- 当前数据库画像（2026-12-19 更新）：`dietary_prefs="不辣"`、`default_pace="多安排夜间的活动"`、`interests=["热闹"]`、`dislikes=["博物馆密集行程枯燥","大排档"]`，证明手动编辑、自动提炼与后端同步均已实际使用。
- 自动化测试 `test_tc02_profile_memory_crud` 覆盖 GET/PUT 持久化，当前通过。
- 偏好会同时进入调研、初稿、评审、微调四个环节；新行程表单顶部会显示“将自动注入以下长期记忆约束”。

---

### 3.7 版本栈与一键回退

#### 对比基线
基线只有一个内存字符串，既没有历史版本，也不能回退。

#### 怎么完成
- **版本写入**：`add_version` 查询该行程最大版本号 +1，写入 `itinerary_versions` 并把 `trips.current_version` 指向新版本（[database.py L263-L296](../backend/database.py#L263-L296)）。
- **版本读取**：`get_trip` 组装 `versions`、当前版本行程和当前版本的反思日志（[database.py L298-L391](../backend/database.py#L298-L391)）。
- **回退接口**：校验目标版本存在后，仅切换 `trips.current_version`，不删除任何版本（[main.py L131-L146](../backend/main.py#L131-L146)）。

```python
@app.post("/api/trips/{trip_id}/rollback/{version_num}")
def rollback_version(trip_id: str, version_num: int):
    detail = db.get_trip(trip_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="行程不存在")
    target = next((v for v in detail.versions if v.version_num == version_num), None)
    if target is None or target.itinerary is None:
        raise HTTPException(status_code=404, detail=f"版本 v{version_num} 不存在")
    updated = db.set_current_version(trip_id, version_num)
    ...
    return {"trip_id": trip_id, "current_version": updated.current_version, "itinerary": updated.itinerary}
```

- **前端版本栈**：
  - Hero 右上角版本下拉展示全部版本与摘要（[HTML L3953-L3968](../frontend/ai_travel_agent_pro_ai_new.html#L3953-L3968)）；
  - 点击历史版本进入“预览模式”，主画布立即切换到该版本，顶部出现琥珀色提示条（[HTML L3970-L3977](../frontend/ai_travel_agent_pro_ai_new.html#L3970-L3977)、[L1545-L1560](../frontend/ai_travel_agent_pro_ai_new.html#L1545-L1560)）；
  - “回退并设为当前版本”调用 `/rollback/{n}`，随后重新拉取详情（[HTML L5622-L5651](../frontend/ai_travel_agent_pro_ai_new.html#L5622-L5651)）；
  - “返回最新版”仅退出预览而不写库（[HTML L5612-L5620](../frontend/ai_travel_agent_pro_ai_new.html#L5612-L5620)）。

#### 当前效果
- 当前数据库有 **6 条行程 / 8 个版本**：成都演示行程 v1→v2、东京 3 日行程 v1→v2，其余各 1 版。
- 自动化测试 `test_tc01_tc03_tc04_tc06_full_lifecycle` 验证微调生成 v2 后回退到 v1，`current_version` 与行程内容正确恢复，当前通过。
- 回退后历史版本仍保留在版本栈中，可再次切回。

---

### 3.8 地点细节咨询（只读旁路，不改行程）

#### 对比基线
基线完全没有“针对某一站提问”的能力；任何输入都只能重新生成整份行程。

#### 怎么完成

**1. 独立 Agent（[place_qa.py L15-L134](../backend/agents/place_qa.py#L15-L134)）**
- `generate_place_answer()` 只接收 `DayPlan` 与单个 `Activity` 的文本上下文，不传入也不返回 `ItineraryData`，从类型层面避免改动行程。
- 系统提示词明确禁止重新规划、替换、改时间、改预算或声称修改了安排。

```text
你是「地点细节咨询」助手。用户正在查看一份已经确定的旅行行程，并针对其中一站的地点提问。
你的唯一任务是：围绕这一站的地点信息，回答与到访该地点相关的实用细节，例如停车、开放/闭馆时间、预约与门票、怎么去、无障碍设施、周边餐饮口味、拍照时段等。
【硬性规则，必须逐条遵守】
1. 只回答这一个地点 / 这一站安排的问题，不要重新规划行程，不要提出替换、删改、调序、改时间、改预算的修改方案，更不要声称已经修改了任何安排。
2. 如果用户要求你调整行程（例如把这一站换成别的地方、改时间、取消、压缩预算、换餐厅等），不要执行，也不要给出修改后的行程；只用一两句话说明「地点咨询不会修改行程」，并建议用户改用右侧的「AI 行程微调助手」。
3. 涉及开放/闭馆时间、票价、停车、预约等实时信息时，请优先使用 deepseek_web_search 联网核实，并在答案中提醒信息可能变动、以官方最新公告为准。若搜索不可用或查不到可靠结果，必须明确说明「未核实到最新信息」，再给出通用建议，禁止编造具体的时刻、价格或预约规则。
4. 用简体中文回答：先用一句话给出直接结论，再按需列出 2~4 条要点（用「- 」开头），总字数控制在 200 字以内。不要输出 Markdown 标题或代码块。
5. 只围绕指定地点作答，不要长篇泛谈整个目的地。
```

**2. 只读编排（[orchestrator.py L442-L528](../backend/agents/orchestrator.py#L442-L528)）**

```python
async def ask_place_question(trip_id, req, api_key=None) -> PlaceQuestionResponse:
    detail = db.get_trip(trip_id)
    ...
    version_num, itinerary, day, activity = _resolve_place_context(detail, req)
    history = [
        m for m in db.list_place_qa_messages(trip_id)
        if m.version_num == version_num and m.day == req.day
        and m.activity_index == req.activity_index and m.activity_name == activity.name
    ]
    result = await asyncio.to_thread(generate_place_answer, client,
        trip_title=itinerary.trip_title, destination=itinerary.destination,
        total_days=len(itinerary.days), day=day, activity=activity,
        activity_order=req.activity_index, history=history, question=question)
    saved = db.add_place_qa_message(trip_id=trip_id, version_num=version_num,
        day=req.day, activity_index=req.activity_index, activity_name=activity.name,
        question=question, answer=answer, sources=sources)
    return PlaceQuestionResponse(..., itinerary_changed=False, message=saved)
```

全程不调用 `refine_itinerary`、`add_version`、`set_current_version`、`add_chat_message`、`extract_candidate_memories`。

**3. 独立存储与线程隔离**
- 独立表 `place_qa_messages`（[database.py L102-L113](../backend/database.py#L102-L113)）；
- 线程按 `trip_id + version_num + day + activity_index + activity_name` 隔离，不同站点互不串话；行程改版后同名活动才会继承旧线程；
- 支持 `version_num` 指定历史版本咨询，不改变 `current_version`；
- 删除行程时一并清理 `place_qa_messages`（[database.py L393-L400](../backend/database.py#L393-L400)）。

**4. 前端交互（单文件 HTML）**
- 每张活动卡片有「问问这一站」按钮（[HTML L4153-L4160](../frontend/ai_travel_agent_pro_ai_new.html#L4153-L4160)），点击后把该站引用挂到右侧输入框上方（`attachPlaceReference`，[L5080-L5105](../frontend/ai_travel_agent_pro_ai_new.html#L5080-L5105)），并显示绿色“只读”标记，输入框切为地点问题占位符。
- 提供 4 个快捷问题：附近停车、开放/闭馆时间、预约/买票、带老人小孩（[L5014-L5019](../frontend/ai_travel_agent_pro_ai_new.html#L5014-L5019)）。
- 提交逻辑 `submitPlaceQuestion`（[L5294-L5365](../frontend/ai_travel_agent_pro_ai_new.html#L5294-L5365)）：Live 调用 `/place-qa`（传 `day/activity_index/question/version_num`）；Mock 由 `answerPlaceQuestion` 按关键词规则回答并识别“听起来像改行程”的请求。
- 回答以独立样式渲染，底部固定“只读咨询 · 未改行程”标识，带来源链接；失败时在输入框上方显示错误卡片并把原问题保留在输入框（[L5403-L5429](../frontend/ai_travel_agent_pro_ai_new.html#L5403-L5429)、[L5277-L5281](../frontend/ai_travel_agent_pro_ai_new.html#L5277-L5281)）。
- 点击活动“问问这一站”不会打开单独弹窗，而是在右侧 AI 助手内切换为“站点咨询模式”；可通过引用条右侧 `×` 移除引用回到普通微调（与设计初稿的独立弹窗不同，属实际实现调整）。

#### 当前效果
- 当前数据库 `place_qa_messages` 有 3 条真实问答记录；前端已支持刷新后恢复线程。
- `test_place_qa.py` 8 个用例全部通过，覆盖：回答细节且行程/版本/对话/调研来源逐字段不变、改行程请求不产生版本、线程按地点与版本隔离、参数校验失败不调用模型、模型失败返回 502 且不落库、缺 Key 返回 503、提示词范围约束、删除行程级联清理。
- 自动化测试中模拟“把这站改到下午，再压缩 200 元预算”仍返回 `itinerary_changed=false`，且版本栈/对话/问答数量均符合预期。

---

### 3.9 地理编码、路线校验与路线地图

#### 对比基线
基线完全没有坐标、距离或地图能力，无法发现跨区折返。

#### 怎么完成

**1. 地理编码服务（[geo_resolver.py L377-L438](../backend/services/geo_resolver.py#L377-L438)）**
- 仅对缺失坐标的活动并发解析，`Semaphore(4)`、单请求超时 4s、`trust_env=True` 感知系统代理；
- 三级链路：`geo_cache`（SQLite）→ Photon → Nominatim；
- Photon 与 Nominatim 各自独立熔断：一个不可达时另一个仍可继续；
- Nominatim 按官方 1 请求/秒政策做全局时间槽排队（1.1s 间隔，[L41-L49](../backend/services/geo_resolver.py#L41-L49)）；
- 活动查询词先「目的地 + 清洗后的活动名」（去掉括号、餐次前缀），无结果或被拒后退化到「目的地 + 片区」；
- **城市中心解析**优先使用 Nominatim，并改用 `city2:*` 新缓存键，规避旧版 Photon 把“东京”解析成浙江同名村落的历史缓存污染（[L251-L281](../backend/services/geo_resolver.py#L251-L281)）；
- **防跨省飞线**：候选点距城市中心 > 80 km 且片区不是明确远郊区县（市/县/旗/镇/乡/自治县/自治州）时丢弃（[L300-L311](../backend/services/geo_resolver.py#L300-L311)）；
- **聚簇兜底**：若城市中心本身解析错导致所有候选被拒，但至少 2 个被拒候选彼此相距 ≤ 30 km，则改用该簇为基准重新接纳（[L284-L297](../backend/services/geo_resolver.py#L284-L297)、[L421-L427](../backend/services/geo_resolver.py#L421-L427)）；
- Haversine 公式计算球面直线距离，`_apply_day_distances` 写入每日 `total_distance_km`（保留 1 位小数，[L58-L73](../backend/services/geo_resolver.py#L58-L73)、[L362-L374](../backend/services/geo_resolver.py#L362-L374)）。

**2. 与反思闭环集成**
- 生成流程在初稿通过 Pydantic 后、Critic 评审前执行一次坐标解析；每次修正后再次重算，并推送 `geocoding` 步骤（[orchestrator.py L115-L135](../backend/agents/orchestrator.py#L115-L135)、[L220-L240](../backend/agents/orchestrator.py#L220-L240)）；
- Critic 规则硬校验读取坐标，执行 18 km 单段、25/35 km 单日、2.2 倍折返检测（[critic.py L63-L114](../backend/agents/critic.py#L63-L114)）；
- 微调后只对新增/缺失坐标的活动解析并重算每日跨度（[orchestrator.py L387-L407](../backend/agents/orchestrator.py#L387-L407)）；
- 任何网络/解析异常均静默降级，不影响主流程返回。

**3. 队列/缓存**
- `geo_cache` 表字段：`query_key, lat, lng, source, updated_at`（[database.py L122-L128](../backend/database.py#L122-L128)）；
- 访问封装：`get_geo_cache` / `set_geo_cache`（[database.py L550-L575](../backend/database.py#L550-L575)）。

**4. 前端路线地图 Tab（[HTML L1693-L1732](../frontend/ai_travel_agent_pro_ai_new.html#L1693-L1732)、[L4454-L4936](../frontend/ai_travel_agent_pro_ai_new.html#L4454-L4936)）**
- Leaflet 1.9.4，按天分色（4 色循环）绘制折线与带序号圆形标点；
- 相邻站直线跨度 > 18 km 的线段变为**红色虚线 + 红色距离浮标**（与后端规则硬校验阈值一致，[HTML L4777-L4806](../frontend/ai_travel_agent_pro_ai_new.html#L4777-L4806)）；
- 天筛选胶囊显示“Day N · X.X km”；右侧「轨迹节点顺序」可点击定位；地图弹窗支持“在时间轴中定位”；
- 时间轴卡片上的“地图定位”按钮跳转到地图 Tab 并 `flyTo` 对应标记（[HTML L4905-L4936](../frontend/ai_travel_agent_pro_ai_new.html#L4905-L4936)）；
- 无坐标或 Leaflet 加载失败时显示友好空状态；底图支持「OSM 柔和中文」（HOT 主端点失败自动降级 OSM 标准瓦片）与「ArcGIS 街道」（`maxNativeZoom: 13`，避免高缩放出现无数据提示），见 [HTML L4458-L4492](../frontend/ai_travel_agent_pro_ai_new.html#L4458-L4492)。

#### 当前效果
- 当前数据库 `geo_cache` 24 条；实测东京行程 `trip-4b88e75620b9` 的 8 个活动全部有坐标，Day 1 累计 5.3 km、Day 2 累计 1.4 km（来自实时接口返回）。
- `test_geo_resolver.py` 6 个用例全部通过：Photon 故障不影响 Nominatim 降级、城市中心优先 Nominatim 且忽略旧 `city:东京` 缓存、东京历史故障复现场景全部恢复坐标、双 provider 都错时聚簇兜底、Nominatim 请求间隔 1.1s、防飞线仍能拒绝同名外地点。
- 真实生成记录中的反思修正已利用地理规则（东京 3 日行程首轮 5.8 分，修正后 8.2 分）。

---

### 3.10 零密钥动态配图服务

#### 对比基线
基线没有任何配图能力，行程仅为纯文本。

#### 怎么完成

**1. 目标筛选与降级队列（[image_resolver.py L687-L772](../backend/services/image_resolver.py#L687-L772)）**
- 封面：预置城市封面优先（成都/京都/青岛/东京/丹麦及中英文别名，[L19-L54](../backend/services/image_resolver.py#L19-L54)）；若历史数据误用其他城市封面或占位图会主动纠正；
- 活动：已有合法 `image_url` 跳过；否则用 `image_query` 与活动名构造降级查询队列；
- 兜底：封面为目的地预置图或本地生成 SVG 占位封面（`cover_placeholder_<hash>.svg`，[L246-L292](../backend/services/image_resolver.py#L246-L292)）；活动按分类回退到 `assets/` 本地图（美食→`food-sichuan.png`、文化/景点→`cat-culture.png`、住宿/休闲→`cat-hotel.png`）。

**2. 查询词清洗（[image_resolver.py L102-L232](../backend/services/image_resolver.py#L102-L232)）**
- 去括号、副标题，英文去停用词，最多保留前 3 个实词（如 `"Tokyo Marunouchi winter illumination with Tokyo Station night view"` → `"Tokyo Marunouchi Station"`）；
- 封面降级阶梯：`cover_image_query` → `"{目的地核心} skyline"` → `destination`；活动：`image_query` → 活动名。

**3. 数据源与路由（[image_resolver.py L444-L578](../backend/services/image_resolver.py#L444-L578)）**
- 中文查询走 `zh.wikipedia.org`（`generator=search`、`prop=pageimages`、`pithumbsize=1200`、`gsrlimit=5`）；
- 英文查询走 `en.wikipedia.org` 与 `commons.wikimedia.org`（`gsrnamespace=6`、`gsrlimit=12`、`iiprop=url|size|mime`、`iiurlwidth=1200`）；
- 生产流程启用 `fast_mode`：优先单一数据源，命中即返回；未命中再查 Commons，降低 Wikimedia 429 概率。

**4. 候选图过滤与打分（[image_resolver.py L70-L99](../backend/services/image_resolver.py#L70-L99)、[L309-L389](../backend/services/image_resolver.py#L309-L389)）**
- 允许 MIME：`image/jpeg`、`image/jpg`、`image/png`、`image/webp`；剔除 `.svg`/`.gif` 等；
- 标题/文件名含 `map/logo/flag/icon/locator/coat_of_arms/diagram/seal/chart/plan/svg/gif` 等直接丢弃；
- 宽或高 < 240 px 丢弃；
- 封面要求横图（`width/height >= 0.9`，`>=1.25` 且宽度高者优先）；活动图允许竖图但横图高清得分更高。

**5. 网络稳定性与本地镜像（[image_resolver.py L89-L99](../backend/services/image_resolver.py#L89-L99)、[L392-L441](../backend/services/image_resolver.py#L392-L441)、[L581-L684](../backend/services/image_resolver.py#L581-L684)）**
- 单请求 3.0s、单图 10s、整轮总预算 15s、API 并发 1、最多 2 次重试（429 时按 `Retry-After` 上限 0.8s 等待）、连续失败 4 次熔断；
- 命中远端图后下载至 `backend/static/img_cache/<sha1>.<ext>` 并写 `image_cache` 表；只有真正下载成功才写缓存，兜底图不写缓存；
- 缓存键为 `cover:<归一化查询>` 或 `act:<归一化查询>`，重复生成秒级命中；
- 所有异常静默降级至本地兜底，不阻塞主流程。

**6. 前端兜底（[HTML L3418-L3524](../frontend/ai_travel_agent_pro_ai_new.html#L3418-L3524)）**
- 预置目的地封面、非预置目的地生成带目的地名的 SVG 占位封面（data URL）、无效/失败图片按分类回退；封面加载失败时按 `data-destination` 选择对应兜底，不会误回退到成都图。

#### 当前效果
- 当前数据库 `image_cache` 45 条，`backend/static/img_cache` 有 37 个本地镜像文件；实测东京行程 8/8 活动都有 `image_url`，台州行程封面命中本地 `/static/img_cache/...jpg`。
- `test_image_resolver.py` 共 9 个用例，8 个通过；唯一失败项是 `test_real_landscape_cover_recall[雷克雅未克]`：该测试会真实访问 Wikimedia，本次运行因外部网络/限流未召回到横图而回退为 SVG 占位封面；`西安` 用例通过。这说明**离线或外网受限时兜底逻辑生效，但真实网络召回稳定性受外部服务影响**。
- 单元测试同时证明：停用词清洗、括号/副标题剥离、查询阶梯去重、候选打分淘汰 map/竖图、按语种路由、兜底结果不写缓存、成功结果按归一化键缓存。

---

### 3.11 SSE 实时进度与流式解析

#### 对比基线
基线是 Streamlit 同步阻塞，只有一个转圈文案（`st.spinner`，[local_travel_agent.py L123-L137](../../local_travel_agent.py#L123-L137)），用户看不到内部阶段。

#### 怎么完成

**后端**：[orchestrator.py L29-L30](../backend/agents/orchestrator.py#L29-L30) 定义统一 SSE 帧格式：

```python
def _sse(event: str, data: Dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
```

[generate_trip_stream](../backend/agents/orchestrator.py#L46-L322) 通过异步生成器依次 `yield` 事件，路由以 `StreamingResponse(..., media_type="text/event-stream")` 返回，并设置 `Cache-Control: no-cache`、`X-Accel-Buffering: no`（[main.py L63-L76](../backend/main.py#L63-L76)）。

**前端**：[consumeSSEStream](../frontend/ai_travel_agent_pro_ai_new.html#L2762-L2809) 用 `fetch` + `ReadableStream` 读取，按 `\n\n` 切分块，解析 `event:` 与 `data:` 行并 `JSON.parse`。

**六步进度遮罩**（[HTML L1412-L1448](../frontend/ai_travel_agent_pro_ai_new.html#L1412-L1448)、[L6017-L6186](../frontend/ai_travel_agent_pro_ai_new.html#L6017-L6186)）：

| 步骤 | 展示文案 | 后端事件映射 |
| :--- | :--- | :--- |
| 1 | 读取个人偏好与长期记忆 | `step=memory` |
| 2 | 联网调研当地景点、餐饮与气候 | `step=researching/researcher` |
| 3 | 编排逐日路线与预算初稿 | `step=planning/planner` |
| 4 | 校验路线顺路度与预算合规性 | `step=critiquing/geocoding/critic` |
| 5 | 按评审建议深度优化行程 | `step=revising/revise` |
| 6 | 匹配实景配图并保存行程版本 | `step=enriching_images/storage/saving` |

- 前端会把技术日志脱敏显示（去掉 `[Memory]` 等前缀，`deepseek_web_search→联网搜索`、`SQLite→偏好库`、`Pydantic→数据` 等，[L6045-L6054](../frontend/ai_travel_agent_pro_ai_new.html#L6045-L6054)）；
- `sources` / `draft` / `critique` 事件会写入步骤详情并更新步骤状态（`running/done/warn`），`critique` 中 `passed=false` 时把步骤 4 标为 `warn`、步骤 5 置为 `running`；
- `final` 到达后关闭遮罩、将新行程置顶、选中并渲染；`error` 或异常关闭遮罩并 toast 提示；
- 进度条按完成步骤数平滑计算，最高 100%。

#### 当前效果
- 自动化测试 `test_tc01...` 完整解析 SSE 文本并验证 `sources/draft/critique×2/final` 事件顺序与内容；`test_tc05` 验证无 Key 时通过 SSE `error` 事件返回“API Key”提示而不是 HTTP 崩溃，当前通过。
- 实际 Live 生成时，中间画布遮罩会随后端每个步骤实时更新；生成完成后自动渲染看板。
- Mock 模式下 `simulateGenerateTripSSE` 也按同样的 6 步节奏模拟事件与统计，便于无 Key 演示。

---

### 3.12 现代前端工作台与初稿差异说明

#### 整体布局
- 三栏：左侧可展开侧边栏（轨道 72px / 展开 292px）、中间自适应画布、右侧 AI 助手（默认 356px，可拖动 320~680px 并记忆到 `localStorage`，可折叠）；
- 移动端（<1024px）顶部栏提供“菜单 / 微调”抽屉，遮罩点击关闭（[HTML L1285-L1305](../frontend/ai_travel_agent_pro_ai_new.html#L1285-L1305)）；
- 桌面分隔条支持鼠标拖动、方向键微调、双击恢复默认（[L3675-L3835](../frontend/ai_travel_agent_pro_ai_new.html#L3675-L3835)）。

#### 中间主画布

| 模块 | 实现要点 | 代码位置 |
| :--- | :--- | :--- |
| Hero 封面 | 目的地封面、标题、日期范围、版本下拉、导出下拉、AI 面板折叠 | [L1453-L1534](../frontend/ai_travel_agent_pro_ai_new.html#L1453-L1534) |
| 4 张 KPI 卡 | 行程周期、预算执行率进度条、AI 反思终评（含提升分）、出行画像与注入记忆数 | [L3979-L4024](../frontend/ai_travel_agent_pro_ai_new.html#L3979-L4024) |
| 气候贴士 | 默认单行截断，可展开全文 | [L1562-L1577](../frontend/ai_travel_agent_pro_ai_new.html#L1562-L1577)、[L3618-L3636](../frontend/ai_travel_agent_pro_ai_new.html#L3618-L3636) |
| 逐日时间轴 | 日期筛选胶囊（含日期/星期/项目数）；每天一体式 `.day-panel`；活动大图（最小 236px 高）+ 明确信息层级；交通/雨天备选常驻；微调高亮；容器查询 ≤600px 自动改上图下文 16:9 | [L4072-L4223](../frontend/ai_travel_agent_pro_ai_new.html#L4072-L4223)、[CSS L257-L377](../frontend/ai_travel_agent_pro_ai_new.html#L257-L377) |
| 图片灯箱 | 点击大图打开，最高 68vh，可左右键/按钮切换当前筛选下全部活动，Esc 或点击遮罩关闭 | [HTML L2018-L2033](../frontend/ai_travel_agent_pro_ai_new.html#L2018-L2033)、[L4948-L5012](../frontend/ai_travel_agent_pro_ai_new.html#L4948-L5012) |
| 预算分析 | 预算结余/超支横幅 + 执行率；Chart.js 环形图 + 分类明细；每日花费柱状图 + 日均预算虚线 | [L4230-L4334](../frontend/ai_travel_agent_pro_ai_new.html#L4230-L4334) |
| AI 反思报告 | Round 1→2 分数跃升、四维对比条、每轮规则校验/问题/修改指令 | [L4336-L4439](../frontend/ai_travel_agent_pro_ai_new.html#L4336-L4439) |
| 调研来源 | 四维覆盖卡片 + 可跳转来源卡片（标题/域名/类别） | [L1667-L1691](../frontend/ai_travel_agent_pro_ai_new.html#L1667-L1691)、[L4441-L4452](../frontend/ai_travel_agent_pro_ai_new.html#L4441-L4452) |
| 路线地图 | Leaflet 轨迹、分色、超距红色告警、节点列表、底图切换、时间轴互跳 | [L1693-L1732](../frontend/ai_travel_agent_pro_ai_new.html#L1693-L1732)、[L4454-L4936](../frontend/ai_travel_agent_pro_ai_new.html#L4454-L4936) |

**一体式日程面板样式节选**（[HTML L257-L377](../frontend/ai_travel_agent_pro_ai_new.html#L257-L377)）：

```css
#itinerary-days-container { container-type: inline-size; }
.activity-row {
  display: grid;
  grid-template-columns: minmax(0, 0.82fr) minmax(0, 1.18fr);
  gap: 1.25rem;
  padding: 1.25rem;
}
.activity-media { min-height: 236px; border-radius: 0.9rem; overflow: hidden; cursor: zoom-in; }
@container (max-width: 600px) {
  .activity-row { grid-template-columns: minmax(0, 1fr); gap: 0.9rem; padding: 1rem; }
  .activity-media { min-height: 0; aspect-ratio: 16 / 9; }
}
```

#### 左侧边栏
- 品牌与“新建旅行规划”按钮；
- 长期记忆标签（按类别着色/图标、计数、可删除、新增后脉冲动效）；
- 历史行程列表（封面、标题、天数/版本、当前指示、删除确认）；
- 底部模式徽标（Live / Live 离线 / Mock）与设置入口。

代码位置：[侧边栏标记 L1308-L1404](../frontend/ai_travel_agent_pro_ai_new.html#L1308-L1404)、[renderSidebar L3844-L3918](../frontend/ai_travel_agent_pro_ai_new.html#L3844-L3918)。

#### 右侧 AI 助手
- 统一时间线混排普通微调对话与地点只读咨询（按 `created_at` 排序，[L5374-L5391](../frontend/ai_travel_agent_pro_ai_new.html#L5374-L5391)）；
- 普通模式：快捷微调胶囊、版本徽标、带“已生成 vX · 查看改动”的助手消息、候选记忆确认卡片；
- 站点咨询模式：只读引用条、4 个快捷问题、独立回答样式与来源、错误卡片、原问题保留；
- 输入区：Enter 发送 / Shift+Enter 换行；请求中禁用重复提交；错误自动恢复。

代码位置：[标记 L1743-L1814](../frontend/ai_travel_agent_pro_ai_new.html#L1743-L1814)、[渲染与提交流程 L5024-L5939](../frontend/ai_travel_agent_pro_ai_new.html#L5024-L5939)。

#### 弹窗与辅助
- 新建行程表单（见 3.1）；
- 长期记忆新增弹窗（[L1912-L1944](../frontend/ai_travel_agent_pro_ai_new.html#L1912-L1944)）；
- 设置弹窗（Live/Mock、API 地址、DeepSeek Key，[L1946-L1996](../frontend/ai_travel_agent_pro_ai_new.html#L1946-L1996)）；
- 删除确认弹窗（[L1998-L2016](../frontend/ai_travel_agent_pro_ai_new.html#L1998-L2016)）；
- Toast 通知（[L3526-L3545](../frontend/ai_travel_agent_pro_ai_new.html#L3526-L3545)）；
- 无脚本图标：所有图标为内联 SVG（`chevron-left/right`、`maximize-2`、`lock`、`loader-circle` 等），不依赖图标字体。

#### 当前效果
- 单文件 HTML 可直接在浏览器打开并连接 `http://127.0.0.1:8000`；实测后端健康、6 条行程详情均能加载渲染。
- 页面在 1024~1199px 窄桌面会自动收起右侧 AI 面板，避免挤压缩小时间轴（[L6534-L6550](../frontend/ai_travel_agent_pro_ai_new.html#L6534-L6550)）。
- 打印样式会隐藏左右栏、顶部栏、按钮与非打印元素，并避免单日卡片跨页断裂（[CSS L1201-L1279](../frontend/ai_travel_agent_pro_ai_new.html#L1201-L1279)）。

#### 与初稿差异说明
早先《设计文档（初稿）》中描述的是 React 18 + TypeScript + Vite + Tailwind + `recharts` 组件化前端；实际推进时选择了**单文件 HTML + CDN（Tailwind / Chart.js / Leaflet）** 以最快完成交互闭环与视觉打磨，因此：
- 实际运行的图表库是 **Chart.js**，地图是 **Leaflet**，图标为内联 SVG；
- `frontend/src/api/client.ts`、`frontend/src/types/travel.ts` 仍与后端契约保持同步，可用于后续迁移到 React；但 `src/App.tsx` 与 7 个 `components/*.tsx` 当前只有占位注释；
- 初稿 3.5 节的配图参数（3.5s 超时、Semaphore 4 等）已变化，本文档以当前代码为准（单请求 3.0s、总预算 15s、API 并发 1、fast_mode 单源优先）。
- 初稿 7.2 节描述地点咨询为 `#place-qa-modal` 独立弹窗；实际实现改为复用右侧 AI 助手，通过“站点引用条”进入只读咨询模式，减少重复渲染与移动端遮挡。

---

### 3.13 结果导出：精准时段 ICS、Markdown 与打印 PDF

#### 对比基线
基线 `.ics`（[local_travel_agent.py L12-L59](../../local_travel_agent.py#L12-L59)）只识别英文 `Day N`，默认从当天排期，每天只有一个全天事件且 `DTEND == DTSTART`，中文“第 1 天”或具体时段无法导入为精准日程。

#### 怎么完成

**1. 后端精准时段 ICS（[exporter.py L22-L70](../backend/services/exporter.py#L22-L70)）**

```python
for idx, act in enumerate(day_obj.activities):
    time_match = re.search(r"(\d{1,2}):(\d{2})\s*[-~至]\s*(\d{1,2}):(\d{2})", act.time_slot or "")
    lines.append("BEGIN:VEVENT")
    lines.append(f"UID:travel-agent-{ymd}-{day_obj.day}-{idx}@aitravelpro")
    if time_match:
        sh, sm, eh, em = time_match.groups()
        lines.append(f"DTSTART:{ymd}T{int(sh):02d}{sm}00")
        lines.append(f"DTEND:{ymd}T{int(eh):02d}{em}00")
    else:
        next_day = (datetime.strptime(day_obj.date, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y%m%d")
        lines.append(f"DTSTART;VALUE=DATE:{ymd}")
        lines.append(f"DTEND;VALUE=DATE:{next_day}")   # RFC 5545 全天事件：DTEND 为次日
    lines.append(f"SUMMARY:{_escape_ics(f'[Day {day_obj.day}] {act.name}')}")
    lines.append(f"LOCATION:{_escape_ics(f'{itinerary.destination} {act.district}')}")
    lines.append(f"DESCRIPTION:{_escape_ics(description)}")
```

- 直接遍历 JSON 每日 `date` 与活动 `time_slot`，每个活动一个 `VEVENT`；
- 支持 `09:30 - 12:00`、`09:30~12:00`、`09:30 至 12:00`；
- 无明确时段按 RFC 5545 设为全天事件且 `DTEND` 为次日；
- DESCRIPTION 写入说明、时间、片区、预估花费、交通、雨天备选；
- 文本转义 `\ ; , 换行`（[L11-L19](../backend/services/exporter.py#L11-L19)）。

**2. Markdown 导出（[exporter.py L73-L104](../backend/services/exporter.py#L73-L104)）**
输出标题、目的地/日期/预算/气候、预算构成表、逐日明细（含住宿）与调研来源链接。

**3. 前端导出（[HTML L6213-L6361](../frontend/ai_travel_agent_pro_ai_new.html#L6213-L6361)）**
- Live 模式调用后端 `/export?format=ics|md`，从 `Content-Disposition` 解析 UTF-8 文件名后触发下载；
- Mock 模式在前端按同一规则生成 ICS/Markdown（`handleExportICS` / `handleExportMarkdown`）；
- 打印/PDF：先切回时间轴、清空天数筛选、展开天气贴士，再 `window.print()`；`@media print` 隐藏侧栏、右栏、移动顶栏、拖动手柄、按钮类元素，保留封面与活动大图的打印色彩，卡片 `break-inside: avoid`（[CSS L1201-L1279](../frontend/ai_travel_agent_pro_ai_new.html#L1201-L1279)、[L6353-L6361](../frontend/ai_travel_agent_pro_ai_new.html#L6353-L6361)）。

#### 当前效果
- 实测 `GET /api/trips/demo-chengdu-4d/export?format=ics` 输出：
  - `DTSTART:20261220T093000` / `DTEND:20261220T120000`
  - `SUMMARY:[Day 1] 武侯祠博物馆`
  - `LOCATION:成都 武侯区`
  - 含 `【时间】/【片区】/【花费】/【交通】/【雨天备选】`
- 自动化测试断言 `DTSTART:20261220T093000`、`DTEND:20261220T120000` 和 Markdown 标题，当前通过。
- Live 模式下导出文件名为中文行程标题（经 UTF-8 编码）；浏览器打印可生成无侧栏的 PDF。

---

### 3.14 Live / Mock 双模式与前后端连接

#### 对比基线
基线必须填写 SerpAPI Key 且依赖本地 Ollama 服务，任一条件不满足页面不可用。

#### 怎么完成
- **设置持久化**：运行模式、API 地址、DeepSeek Key 保存在 `localStorage`（[HTML L2544-L2548](../frontend/ai_travel_agent_pro_ai_new.html#L2544-L2548)、[L6453-L6475](../frontend/ai_travel_agent_pro_ai_new.html#L6453-L6475)）；默认模式为 `live`（只有显式保存 `mock` 才进入 Mock）。
- **请求头透传**：`apiHeaders()` 自动附加 `X-DeepSeek-API-Key`（[L3087-L3092](../frontend/ai_travel_agent_pro_ai_new.html#L3087-L3092)）；后端也可从 `.env` 读取 Key（[llm_client.py L16-L20](../backend/agents/llm_client.py#L16-L20)）。
- **Live 初始化**：`initLiveData` 并发请求 `GET /api/profile` 与 `GET /api/trips`，再拉取每条行程详情并归一化为前端结构；失败时徽标显示“Live 离线”并 toast（[L6412-L6451](../frontend/ai_travel_agent_pro_ai_new.html#L6412-L6451)、[L6477-L6501](../frontend/ai_travel_agent_pro_ai_new.html#L6477-L6501)）。
- **Live 服务层**：`LiveApiService` 覆盖全部 REST 与 SSE 接口（[L3094-L3220](../frontend/ai_travel_agent_pro_ai_new.html#L3094-L3220)）。
- **Mock 服务层**：
  - `simulateGenerateTripSSE` 按 6 步节奏模拟并动态构造多日行程、v1/v2 版本和反思日志（[L2569-L2606](../frontend/ai_travel_agent_pro_ai_new.html#L2569-L2606)、[buildDynamicTripRecord L3225-L3383](../frontend/ai_travel_agent_pro_ai_new.html#L3225-L3383)）；
  - `simulateRefineTripSSE` 用规则模拟预算压缩、Day 2 室内替换、Day 1 延后、通用微调，并用正则模拟长期偏好提炼（[L2611-L2699](../frontend/ai_travel_agent_pro_ai_new.html#L2611-L2699)）；
  - `answerPlaceQuestion` 用关键词模拟停车/开放时间/预约/带老人小孩/交通/美食/天气，并识别改行程意图给出只读拒绝（[L2705-L2736](../frontend/ai_travel_agent_pro_ai_new.html#L2705-L2736)）。
- **TS 契约层**：[client.ts](../frontend/src/api/client.ts) 提供与单文件 HTML 内联 `LiveApiService` 等价的类封装（含 `consumeSSEStream`、`askPlaceQuestion`），[travel.ts](../frontend/src/types/travel.ts) 定义全部请求/响应类型。

#### 当前效果
- 实测后端 `GET /api/health` 返回 `{"status":"ok"}`；Live 模式初始化可加载 1 条画像与 6 条行程详情。
- 无 API Key 或断网时，Mock 模式仍能完整演示生成、反思、微调、偏好提炼、版本回退、地点咨询与导出；答辩演示不依赖网络。
- Live 模式错误会以中文 toast/错误卡片呈现，不会静默失败。

---

### 3.15 自动化测试与种子数据

#### 测试套件
| 文件 | 用例数 | 覆盖点 |
| :--- | :--- | :--- |
| [test_api_e2e.py](../backend/tests/test_api_e2e.py) | 4 | 长期画像 CRUD；生成 SSE 完整闭环（规则/评审/修正/配图）；微调 v2 + 记忆候选；回退 v1；ICS/MD 导出；无关发言不生成版本；缺 Key 通过 SSE error 返回 |
| [test_place_qa.py](../backend/tests/test_place_qa.py) | 8 | 只读不改行程、改行程请求不落版本、线程按地点/版本隔离、参数校验、模型失败 502、缺 Key 503、提示词范围、级联删除 |
| [test_geo_resolver.py](../backend/tests/test_geo_resolver.py) | 6 | Photon 独立熔断、城市中心优先 Nominatim 与旧缓存失效、东京故障复现、聚簇兜底、Nominatim 1.1s 间隔、防飞线 |
| [test_image_resolver.py](../backend/tests/test_image_resolver.py) | 9 | 查询词清洗/阶梯、候选过滤与打分、按语种路由、兜底不写缓存、成功按归一化键缓存、真实横图召回（雷克雅未克/西安） |

**最近一次运行（2026-12-21，工作区 `temp/logs/pytest.log`）**：

```text
.................F.........   [100%]
1 failed, 26 passed in 13.57s
FAILED test_image_resolver.py::test_real_landscape_cover_recall[雷克雅未克]
```

失败原因是测试真实请求 Wikimedia，本次网络环境下未召回横图而回退占位封面；其余 26 个用例全部通过，核心业务链路（生成/反思/微调/回退/导出/地点咨询/地理）均通过。

#### 种子数据
[start_backend.ps1](../start_backend.ps1) 在启动前执行 [seed_demo.py](../backend/seed_demo.py)，写入 3 条演示行程（成都 4 日含 v1→v2 与 7.4→9.1 反思日志、京都 5 日、青岛 3 日）。若历史演示行程缺少坐标，脚本会先删除再重建以补齐坐标字段，不触碰用户自建行程。

---

## 4. 数据库设计与当前数据

### 4.1 表结构（[database.py L56-L136](../backend/database.py#L56-L136)）

| 表 | 字段 | 用途 |
| :--- | :--- | :--- |
| `user_profiles` | `id PK`, `dietary_prefs`, `default_pace`, `interests_json`, `dislikes_json`, `updated_at` | 单用户长期画像（`id=1`） |
| `trips` | `id PK`, `title`, `destination`, `start_date`, `num_days`, `budget_limit`, `constraints_json`, `research_sources_json`, `current_version`, `created_at` | 行程主表与原始需求、调研来源 |
| `itinerary_versions` | `id PK AI`, `trip_id`, `version_num`, `itinerary_json`, `critique_logs_json`, `change_summary`, `created_at`，`UNIQUE(trip_id, version_num)` | 版本栈与每版反思日志 |
| `chat_messages` | `id PK AI`, `trip_id`, `role`, `content`, `related_version`, `created_at` | 微调对话 |
| `place_qa_messages` | `id PK AI`, `trip_id`, `version_num`, `day`, `activity_index`, `activity_name`, `question`, `answer`, `sources_json`, `created_at` | 地点只读咨询独立表 |
| `image_cache` | `query_key PK`, `image_url`, `local_path`, `created_at` | 配图缓存（仅远端命中并下载成功后写入） |
| `geo_cache` | `query_key PK`, `lat`, `lng`, `source`, `updated_at` | 坐标缓存（含城市中心 `city2:*` 与活动 `act:*`） |

### 4.2 当前库内快照（实测）

| 项 | 值 |
| :--- | :--- |
| 行程数 | 6（成都 v2、京都 v1、青岛 v1、东京 2 日 v1、东京 3 日 v2、台州临海 v1） |
| 版本数 | 8 |
| 微调对话数 | 7 |
| 地点咨询数 | 3 |
| 配图缓存 | 45 条（本地 `img_cache` 37 个文件） |
| 坐标缓存 | 24 条 |
| 当前画像 | 饮食“不辣”；节奏“多安排夜间的活动”；兴趣“热闹”；雷区“博物馆密集行程枯燥、大排档” |

---

## 5. 提示词汇总索引

| 提示词 | 入口 | 代码位置 | 作用 |
| :--- | :--- | :--- | :--- |
| 四维调研 | `run_researcher` | [researcher.py L54-L71](../backend/agents/researcher.py#L54-L71) | 联网覆盖票务/餐饮/住宿/气候避坑 |
| 初稿系统提示 | `generate_draft_itinerary` | [planner.py L156-L170](../backend/agents/planner.py#L156-L170) | 天数/日期/预算/聚类/记忆/备选/JSON |
| 文案长度规则 | `WORDING_RULES` | [planner.py L14-L20](../backend/agents/planner.py#L14-L20) | 控制描述、交通、备选、贴士字数 |
| 配图词规则 | `IMAGE_QUERY_RULES` | [planner.py L22-L28](../backend/agents/planner.py#L22-L28) | 约束英文封面词与实体活动词 |
| JSON 结构提示 | `SCHEMA_HINT` | [planner.py L30-L66](../backend/agents/planner.py#L30-L66) | 全系统结构化数据总线 |
| 定向修正 | `revise_itinerary` | [planner.py L188-L196](../backend/agents/planner.py#L188-L196) | 按评审报告修复且保持其余稳定 |
| 多轮微调 + 意图判定 | `refine_itinerary` | [planner.py L222-L256](../backend/agents/planner.py#L222-L256) | 只改相关节点、拒绝无关问题、摘要限 40 字 |
| Critic 四维评审 | `evaluate_itinerary` | [critic.py L162-L190](../backend/agents/critic.py#L162-L190) | 路线/节奏/偏好/实用四维打分与修改指令 |
| 长期偏好提炼 | `extract_candidate_memories` | [memory_extractor.py L27-L38](../backend/agents/memory_extractor.py#L27-L38) | 从单句对话提取跨会话可复用偏好 |
| 地点只读咨询 | `PLACE_QA_SYSTEM_PROMPT` | [place_qa.py L15-L31](../backend/agents/place_qa.py#L15-L31) | 只答单站细节、禁止改行程、优先联网核实 |
| JSON 解析重试 | `call_json_model` | [llm_client.py L67-L97](../backend/agents/llm_client.py#L67-L97) | 强制 JSON 模式，带解析错误重试 |

---

## 6. 当前效果结论与已知边界

### 6.1 已验证可用
1. **后端在线**：`GET /api/health` 返回 `{"status":"ok"}`；6 条历史行程可读取，版本栈、对话、地点问答与缓存表均有真实数据。
2. **生成闭环**：SSE 顺序、双层反思、最多 2 轮修正、坐标回填、配图回填、落盘与 final 事件均已由自动化测试与真实数据双重验证。
3. **记忆闭环**：长期画像持久化并注入调研/规划/评审/微调；对话偏好候选可确认入库；短期微调可生成版本且无关问题不产生版本。
4. **地点咨询**：独立表、独立 Agent、线程隔离、失败不落库、行程/版本/对话/来源逐字段保持不变。
5. **地理与配图**：坐标解析含防飞线与缓存修复；地图 Tab 与超距红色告警可用；配图本地缓存与兜底图可用。
6. **导出**：精准时段 ICS 已通过实时接口验证；Markdown 与打印 PDF 样式可用。
7. **测试**：26/27 通过；唯一失败为依赖真实外网图片召回的非确定性用例。

### 6.2 已知边界与后续可改进项
- **前端形态**：运行时是单文件 HTML + CDN；`frontend/src` 的 React 组件为占位文件，TypeScript 客户端/类型仅作为契约层存在。若后续要工程化，可按该契约迁移到 Vite 构建。
- **微调后未复评**：`/refine` 生成新版本时沿用旧版本 `critique_logs`，不会自动重新触发 Critic；新版本反思分数仍显示旧评审结果（Mock 模式同理沿用）。
- **微调高亮**：后端未计算 `modified_activity_keys`，Live 模式下不会显示“已微调”标签；该字段已在 schema 与前端预留。
- **流式 token**：后端 `/refine` 只推送 `step` / `final`，未推送增量 `token`；前端的逐字展示为本地打字机动画。`LiveApiService.refineTripStream` 已预留 `token/delta/chunk` 处理，后续后端可直接增量推送。
- **外部依赖**：配图（Wikimedia）与地理（Photon/Nominatim）均为公网服务；网络受限时会降级为本地兜底图/跳过坐标。`test_real_landscape_cover_recall` 的偶发失败即来源于此。
- **服务入口**：`main.py` 只挂载 `/static` 与 `/assets`，未托管前端 HTML 根路径；当前通过浏览器直接打开 `frontend/ai_travel_agent_pro_ai_new.html`（或另起静态服务器）访问，Live 模式依赖后端 CORS 放行（`CORS_ORIGINS=["*"]`）。
- **单用户模型**：`user_profiles` 固定 `id=1`，无登录与多用户隔离。

### 6.3 运行与验证方式

```powershell
# 1. 启动后端（自动建 venv、装依赖、写入 3 条演示数据并监听 127.0.0.1:8000）
cd ai-travel-agent-pro
.\start_backend.ps1

# 2. 浏览器打开前端单文件
#    ai-travel-agent-pro/frontend/ai_travel_agent_pro_ai_new.html
#    设置弹窗中选择 Live 模式、确认 API 地址，填写 DeepSeek API Key（或写在 backend/.env）

# 3. 运行自动化测试
cd ai-travel-agent-pro/backend
.\.venv\Scripts\python.exe -m pytest -v tests

# 4. 不联网演示：设置弹窗切换为 Mock 演示模式
```

---

## 7. 三栏工作台与交互原型（当前实现线框）

```text
+-------------------+-----------------------------------------------+------------------------+
| 左侧边栏 72~292px |               中间主画布（自适应）             |  AI 助手 320~680px      |
|                   |                                               |                        |
| [+ 新建旅行规划]  |  [Hero 封面：目的地 · 日期 · 版本▾ · 导出▾]   | AI 旅行助手  [基于 v2] |
|                   |                                               |                        |
| 长期记忆画像 (4)  |  [4 天 3 晚] [预算 91%] [终评 9.1] [悠闲·情侣] |  用户：Day 2 下午换室内 |
| [不辣][热闹]      |                                               |  AI：已调整，生成 v3   |
| [多夜间][避开大排档]| [当季气候与出行贴士：默认单行可展开]         |  [检测到偏好：室内展馆] |
|                   |                                               |  [存入长期记忆][暂不]  |
| 历史行程库        |  [逐日时间轴][预算分析][AI反思报告][来源][地图]|                        |
| • 东京 3 日 (当前) |  -------------------------------------------  |  [引用条：Day 1 · 武侯祠]|
| • 成都 4 日       |  Day 1  12-20 周日 · 老城烟火与蜀汉历史 ¥880  |  [快捷：停车/开放/预约] |
| • 台州临海 2 日   |  +------------------+  09:30-12:00  ¥50        |                        |
|                   |  |  活动大图 236px  |  武侯祠博物馆 [已微调]  |  [只读咨询 · 未改行程] |
| [Live 徽标 / ⚙]   |  |  点击看大图      |  片区/类别/时长         |                        |
|                   |  +------------------+  描述 / 交通 / 雨天备选  |  [输入框：提问或微调]  |
|                   |  [问问这一站] [地图定位] [仅咨询不改行程]     |                        |
+-------------------+-----------------------------------------------+------------------------+
```

- 生成过程中，中间画布覆盖 6 步进度卡片（记忆 → 调研 → 初稿 → 校验 → 修正 → 配图/保存），实时显示当前日志与百分比。
- 点击活动图片打开灯箱；点击“问问这一站”将活动引用到右侧输入框；点击“地图定位”切到地图并聚焦标记；版本下拉可预览历史版本并在顶部提示条一键回退。
