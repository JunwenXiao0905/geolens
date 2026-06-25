# 基于 GeoAgent 的 GIS 智能体架构改进方案

> 日期：2026-05-31（更新：2026-06-02）
>
> 目标：基于 GeoAgent 的现有架构，提出架构改进方案：
> - Planner：交互式改造（interrupt 循环澄清意图）
> - Coder：借鉴 aider 的 editblock 格式 + 执行循环（而非 ReAct Agent）
> - 代码执行：subprocess 直接执行（与 aider 一致，后续可升级 Docker）
> - 架构简化：8 节点 → 5 节点，prompts 分离，SqliteSaver 持久化
>
> 借鉴参考：
> - LangGraph：https://langchain-ai.github.io/langgraph/
> - Aider：https://github.com/Aider-AI/aider

---

## 〇、优化后的工程目录结构

### 设计原则

1. **借鉴 Aider**：editblock 格式 + 执行循环逻辑（作为黑盒集成）
2. **借鉴 GeoAgent**：logger.py（session 隔离）、tools 分模块
3. **简化模型层**：只支持 deepseek OpenAI 格式
4. **新版 LangGraph**：使用 `create_agent`，无需 node 包装函数
5. **持久化**：SqliteSaver 替代 MemorySaver
6. **按功能分散**：aider 代码按功能分散到 parsers/tools/prompts/agents，而非独立目录

### 目录结构

```
geo_agent/
├── __init__.py
│
├── parsers/                    # 解析器（通用）
│   ├── __init__.py
│   └── editblock.py            # editblock 格式解析（来自 aider editblock_coder.py）
│                               # 函数：parse_editblocks(content) -> List[Edit]
│
├── tools/                      # 工具（通用）
│   ├── __init__.py             # 导出所有 tools
│   ├── file_tools.py           # 文件操作
│   │   # read_file(path)
│   │   # write_file(path, content)
│   │   # edit_file(path, old, new)  ← 精确匹配编辑（来自 aider）
│   │   # glob_files(pattern)
│   ├── code_tools.py           # 代码执行
│   │   # execute_python(script_path)
│   │   # run_command(cmd)
│   ├── gis_tools.py            # GIS 元数据
│   │   # read_gis_metadata(path) -> {crs, fields, extent}
│   │   # check_crs(gdf)
│   └── doc_tools.py            # 文档操作
│   │   # read_document(path)
│   │   # write_document(path, content)
│
├── prompts/                    # Prompts（配置层）
│   ├── __init__.py             # 导出所有 prompts
│   ├── planner.py              # Planner prompts（意图澄清 + 数据检查 + 方案确认）
│   ├── manager.py              # Manager prompts + RouteSchema
│   ├── coder.py                # GIS_CODER_SYSTEM_PROMPT（来自 aider，已定制）
│   │   # 包含 editblock 格式说明
│   │   # 包含 GIS 规则（投影、GeoPandas、rasterio）
│   │   # 包含工作流程指导
│   ├── reporter.py             # Reporter prompts
│   └── reviewer.py             # Reviewer prompts（CONTINUE/REVISION）
│
├── agents/                     # Agents（核心逻辑）
│   ├── __init__.py             # 导出所有 agents
│   ├── planner.py              # 交互式 Planner
│   │   # 1 个 interrupt 点，可循环：澄清意图 → 检查数据 → 确认方案
│   │   # 使用 interrupt() + Command(resume=...)
│   ├── manager.py              # Manager
│   │   # 使用 response_format 输出 JSON（无需两节点）
│   │   # RouteSchema: {subtask_num, next, task}
│   ├── coder.py                # Coder（核心：集成 aider 执行循环）
│   │   # 内含 run_loop 逻辑（来自 aider base_coder.py）
│   │   # 循环：调用 LLM → 解析 editblock → 应用编辑 → 执行代码 → 报错则继续
│   │   # 调用：parsers.editblock, tools.file_tools, prompts.coder
│   ├── reporter.py             # Reporter
│   └── reviewer.py             # Reviewer（合并 code/map/report）
│   │   # 检查产出文件是否存在
│   │   # 返回 CONTINUE 或 REVISION
│
├── graph/                      # 图构建（无 node.py）
│   ├── __init__.py             # 导出 build_graph
│   ├── build.py                # 主图构建入口
│   │   # workflow = StateGraph(State)
│   │   # workflow.add_node("Planner", planner_node)  ← 直接用 agent
│   │   # 无需 node 包装函数
│   ├── state.py                # State 定义
│   │   # State（主状态）
│   │   # PlanState（Planner 子状态）
│   │   # ReviewState（Reviewer 子状态）
│   └── routers.py              # 路由逻辑
│   │   # process_router: Manager → Coder/Reporter/END
│   │   # review_router: Reviewer → CONTINUE/REVISION
│
├── model/                      # 简化的模型层
│   ├── __init__.py             # 导出 create_llm
│   └── llm.py                  # 只支持 deepseek OpenAI 格式
│   │   # create_llm(agent_name) -> ChatOpenAI
│   │   # 使用 BaseChatOpenAI + deepseek API
│
├── utils/                      # 通用工具
│   ├── __init__.py
│   ├── logger.py               # session 隔离的彩色日志（保留原设计）
│   ├── paths.py                # 工作目录管理
│   │   # get_working_dir(session_id)
│   │   # ensure_dir(path)
│   └── helpers.py              # 辅助函数
│   │   # extract_message_content(result)
│   │   # format_gis_context(metadata)
│
└── run.py                      # CLI 入口
    # build_graph() + run_with_interaction()
    # 支持 interrupt 循环
```

### 从 Aider 复制的代码（约 200 行）

| 来源文件 | 复制内容 | 目标位置 | 行数 |
|----------|----------|----------|------|
| `aider/coders/editblock_coder.py` | `parse_editblocks()` | `parsers/editblock.py` | ~50 行 |
| `aider/coders/base_coder.py` | `apply_edit()` 精确匹配逻辑 | `tools/file_tools.py` | ~30 行 |
| `aider/coders/base_coder.py` | `run()` 循环逻辑 | `agents/coder.py`（内联） | ~70 行 |
| `aider/coders/editblock_prompts.py` | editblock 格式说明 | `prompts/coder.py` | ~50 行（已定制） |

**不复制**：repo.py（Git）、linter.py、io.py、models.py、commands.py 等

### 删除的文件（旧架构）

| 文件 | 原因 |
|------|------|
| `geo_agent/node.py` | 新版 LangGraph 不需要节点包装函数 |
| `geo_agent/create_agent.py` | 拆分到 `agents/` 目录，每个 agent 一个文件 |
| `geo_agent/agent.py` | 合入 `run.py` 作为入口 |
| `geo_agent_tools/book_tools.py` | 不需要 |
| `geo_agent_tools/data_tools.py` | 合入 `tools/file_tools.py` |
| `geo_agent_tools/io_tools.py` | 合入 `tools/file_tools.py` |

### 删除 Cartographer

**理由**：绑图本质是写 Python 代码（matplotlib、folium），Coder 统一处理

```
旧设计：Manager → Coder → Cartographer → Reporter
新设计：Manager → Coder（数据处理 + 绑图） → Reporter

Coder 任务类型：
- 数据处理：读取 GIS 数据、分析、输出 shp/geojson/tif/csv
- 绑图：写 matplotlib/folium 代码、输出 png/html
```

### 关键改进说明

#### 1. Coder 集成 Aider 执行循环

**核心设计**：将 aider 作为"黑盒"，直接复用其 `run()` 循环逻辑

```python
# agents/coder.py

from parsers.editblock import parse_editblocks
from tools.file_tools import edit_file, write_file
from tools.code_tools import execute_python
from prompts.coder import GIS_CODER_SYSTEM_PROMPT
from model.llm import create_llm

def coder_node(state: State) -> dict:
    """Coder 节点：执行 aider 风格循环（写 → 执行 → 报错 → 改）"""
    
    llm = create_llm("CODE_LLM")
    working_dir = state["working_dir"]
    task = state["current_task"]
    
    messages = [
        {"role": "system", "content": GIS_CODER_SYSTEM_PROMPT.format(working_dir=working_dir)},
        {"role": "user", "content": task},
    ]
    
    # === aider run_loop 逻辑（来自 aider base_coder.py）===
    max_iterations = 10
    output_files = []
    
    for i in range(max_iterations):
        # 1. 调用 LLM
        response = llm.invoke(messages)
        content = response.content
        
        # 2. 解析 editblock（来自 aider）
        edits = parse_editblocks(content)
        
        # 3. 无编辑 → 完成
        if not edits:
            output_files = list(Path(working_dir, "coder").glob("*"))
            break
        
        # 4. 应用编辑（来自 aider 精确匹配逻辑）
        for filename, old, new in edits:
            result = edit_file(f"{working_dir}/{filename}", old, new)
            messages.append({"role": "assistant", "content": content})
            messages.append({"role": "user", "content": result})
        
        # 5. 执行代码
        exec_result = execute_python(f"{working_dir}/coder/main.py")
        if exec_result.error:
            messages.append({"role": "user", "content": f"Error: {exec_result.error}"})
            continue  # 循环修复
    
    return {"output_files": [f.name for f in output_files]}
```

#### 2. Prompts 分离（借鉴 aider）

**旧写法（create_agent.py 内嵌）**：
```python
def create_coder_agent(...):
    prompt = ChatPromptTemplate.from_messages([
        ("system", "You are a coder..."),  # 几百行 prompt 内嵌
        ...
    ])
```

**新写法（prompts/coder.py）**：
```python
CODER_SYSTEM_PROMPT = """
You are a GIS spatial analysis code executor.

Output edits in this format:
<<<<<<
{filename}
-------
{search block}
=======
{replace block}
>>>>>>

GIS Rules:
- Area calculations need equal-area projection (EPSG:5070)
- Use GeoPandas for vectors, rasterio for rasters
"""

CODER_EDIT_FORMAT = """
<<<<<<
coder/analysis.py
-------
gdf = gpd.read_file("data.shp")
=======
gdf = gpd.read_file("data.shp")
gdf = gdf.to_crs("EPSG:5070")
>>>>>>
"""
```

#### 3. Planner 单点交互（可循环）

```python
def planner(state: PlanState) -> PlanState:
    # 1. 意图分析 + 资源盘点 + 方案生成
    plan = generate_plan(state)
    
    # 2. 单点 interrupt：方案确认（可循环多次）
    if need_user_confirm(plan):
        response = interrupt({
            "stage": "plan_confirmation",
            "plan": plan,
            "message": "以上方案是否确认？或提出修改意见。",
        })
        # 用户回复后继续，可以再次 interrupt
        if response != "ok":
            state["user_feedback"] = response
            return state  # 循环重新规划
    
    return {"plan": plan, "confirmed": True}
```

#### 4. SqliteSaver 持久化

```python
from langgraph.checkpoint.sqlite import SqliteSaver

def build_graph():
    workflow = StateGraph(State)
    ...
    # 使用 SqliteSaver 持久化 session
    checkpointer = SqliteSaver.from_conn_string("checkpoints.db")
    return workflow.compile(checkpointer=checkpointer)
```

#### 5. Coder/Cartographer 并行执行

```python
# Manager 路由判断：如果任务同时需要代码处理和绑图
def process_router(state: State) -> str:
    plan = state.get("plan", {})
    needs_code = plan.get("needs_code_processing", False)
    needs_map = plan.get("needs_visualization", False)
    
    if needs_code and needs_map:
        return "parallel_coder_cartographer"  # 并行节点
    elif needs_code:
        return "Coder"
    elif needs_map:
        return "Cartographer"
    ...

# 并行执行
from langgraph.constants import Send

def parallel_execute(state: State):
    return [
        Send("Coder", {"task": state["code_task"]}),
        Send("Cartographer", {"task": state["map_task"]}),
    ]
```

---

## 一、改进架构总览

### 整体结构（新架构）

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                              主 LangGraph 图                                   │
│                                                                                │
│  ┌───────────────────────────────────────────────────────────────────────────┐│
│  │                              Planner                                        ││
│  │                                                                             ││
│  │   Stage 1: 意图澄清                                                         ││
│  │   ├─ 意图分析："火锅店分布" → 模糊                                           ││
│  │   ├─ interrupt："你想分析哪里的火锅店？范围多大？"                            ││
│  │   └─ 用户回复："北京朝阳区，500米内"                                         ││
│  │                                                                             ││
│  │   Stage 2: 数据检查                                                         ││
│  │   ├─ 资源盘点：需要 POI、区界、路网                                          ││
│  │   ├─ 发现缺失：有区界，缺 POI                                                ││
│  │   ├─ interrupt："缺少火锅店 POI 数据，请上传"                                ││
│  │   └─ 用户回复："我用这个 CSV..."                                             ││
│  │                                                                             ││
│  │   Stage 3: 方案确定                                                         ││
│  │   ├─ 综合判断：意图清晰 + 数据就绪                                           ││
│  │   ├─ interrupt："方案：①清洗POI ②缓冲区分析 ③出图，确认？"                   ││
│  │   └─ 用户回复："ok" 或 "改成1000米"                                          ││
│  │                                                                             ││
│  │   输出：plan (清晰的执行方案)                                                 ││
│  └───────────────────────────────────────────────────────────────────────────┘│
│                                   │                                            │
│                                   ▼                                            │
│  ┌───────────────────────────────────────────────────────────────────────────┐│
│  │                              Manager                                        ││
│  │                                                                             ││
│  │   输入：plan from Planner                                                   ││
│  │   输出：RouteSchema (JSON)                                                  ││
│  │       {                                                                     ││
│  │         "subtask_num": "1",                                                 ││
│  │         "next": "Coder" / "Reporter" / "END",                               ││
│  │         "task": "具体任务描述..."                                            ││
│  │       }                                                                     ││
│  │                                                                             ││
│  │   使用 response_format，无需两节点                                           ││
│  └───────────────────────────────────────────────────────────────────────────┘│
│                                   │                                            │
│                                   ▼                                            │
│              ┌────────────────────┴────────────────────┐                      │
│              │                                         │                      │
│              ▼                                         ▼                      │
│  ┌───────────────────────────────┐         ┌───────────────────────────────┐ │
│  │            Coder               │         │           Reporter            │ │
│  │                                │         │                               │ │
│  │  内含 aider run_loop：         │         │  输入：所有产出文件            │ │
│  │                               │         │                               │ │
│  │  while True:                  │         │  输出：Markdown 报告          │ │
│  │    LLM → editblock            │         │                               │ │
│  │    → apply_edit               │         │  保存到 report/report.md      │ │
│  │    → execute_python           │         │                               │ │
│  │    → error? → continue        │         │                               │ │
│  │    → break                    │         │                               │ │
│  │                               │         │                               │ │
│  │  任务类型：                    │         │                               │ │
│  │  - 数据处理 → shp/geojson/tif │         │                               │ │
│  │  - 绑图 → png/html            │         │                               │ │
│  │                               │         │                               │ │
│  │  Cartographer 已删除          │         │                               │ │
│  │  （合并到 Coder）              │         │                               │ │
│  └───────────────────────────────┘         └───────────────────────────────┘ │
│              │                                         │                      │
│              ▼                                         ▼                      │
│  ┌───────────────────────────────────────────────────────────────────────────┐│
│  │                              Reviewer                                       ││
│  │                                                                             ││
│  │  根据上一个 Agent 选择检查内容：                                              ││
│  │                                                                             ││
│  │  if last_agent == "Coder":                                                  ││
│  │      if task_type == "data":                                                ││
│  │          检查 shp/geojson/tif/csv 是否存在                                   ││
│  │      elif task_type == "map":                                               ││
│  │          检查 png/html 是否存在                                              ││
│  │                                                                             ││
│  │  elif last_agent == "Reporter":                                             ││
│  │      检查 report.md 是否存在且完整                                           ││
│  │                                                                             ││
│  │  输出：CONTINUE / REVISION                                                   ││
│  └───────────────────────────────────────────────────────────────────────────┘│
│              │                                         │                      │
│              │                                         │                      │
│              ▼                                         ▼                      │
│         ┌────┴────┐                             ┌────┴────┐                   │
│         │         │                             │         │                   │
│    REVISION  CONTINUE                       REVISION  CONTINUE                │
│         │         │                             │         │                   │
│         ▼         ▼                             ▼         ▼                   │
│      返工       Manager                      返工       Manager                 │
│    (回 Coder)                                    (回 Reporter)                 │
│                                                                                 │
│                                                                                │
│  ┌───────────────────────────────────────────────────────────────────────────┐│
│  │                              Manager                                        ││
│  │                                                                             ││
│  │  收到 CONTINUE → 继续下一个子任务                                             ││
│  │  所有子任务完成 → 输出 END                                                   ││
│  │                                                                             ││
│  │  最终路径：Manager → END                                                    ││
│  └───────────────────────────────────────────────────────────────────────────┘│
│                                   │                                            │
│                                   ▼                                            │
│                                  END                                           │
│                                                                                │
│  ┌───────────────────────────────────────────────────────────────────────────┐│
│  │                           配置与持久化                                      ││
│  │                                                                             ││
│  │  持久化：SqliteSaver ("checkpoints.db")                                     ││
│  │  模型：deepseek OpenAI 格式                                                 ││
│  │  节点数：5 个 (Planner + Manager + Coder + Reporter + Reviewer)             ││
│  │  循环机制：aider run_loop (Coder 内部)                                       ││
│  │  交互机制：interrupt + Command(resume)                                      ││
│  └───────────────────────────────────────────────────────────────────────────┘│
│                                                                                │
└──────────────────────────────────────────────────────────────────────────────┘
```

### 节点流程图（简化版）

```
START → Planner → Manager → [路由判断]
                              │
              ┌───────────────┼───────────────┐
              │               │               │
              ▼               ▼               ▼
            Coder          Reporter          END
              │               │
              ▼               ▼
          Reviewer        Reviewer
              │               │
              ▼               ▼
        ┌─────┴─────┐   ┌─────┴─────┐
        │           │   │           │
    REVISION    CONTINUE REVISION  CONTINUE
        │           │   │           │
        ▼           ▼   ▼           ▼
     (返工)      Manager (返工)    Manager
     Coder           │ Reporter        │
                      ▼                 ▼
                  [判断]             [判断]
                      │                 │
                      ▼                 ▼
                  下一步/END          END
```

### 核心改动对比

| 模块 | 当前（旧） | 改进后（新） |
|------|-----------|-------------|
| **Planner** | TaskParser → DataReader → TaskPlanner 串行，6 类固定分类 | 单节点 + 1 interrupt，循环澄清意图、检查数据、确认方案 |
| **Manager** | 两节点输出 JSON（分析 + 格式化） | 单节点 + response_format 直接输出 |
| **Coder** | 5 节点串行（写→审→调→执行→总结） | 内含 aider run_loop，自主循环写→执行→改 |
| **Cartographer** | 5 节点串行 | **删除**，合并到 Coder（绑图也是写代码） |
| **Reviewers** | 3 个独立节点 (Code/Map/Report) | 合并为 1 个复用节点 reviewer.py |
| **Node 包装** | node.py 手动包装函数 | **删除**，直接用 agent 作为节点 |
| **Prompts** | 内嵌在 create_agent.py | 分离到 prompts/ 目录 |
| **模型层** | 支持 7+ providers | 只支持 deepseek OpenAI 格式 |
| **持久化** | MemorySaver（内存） | SqliteSaver（磁盘持久化） |

### 节点数变化

| 指标 | 旧架构 | 新架构 |
|------|--------|--------|
| **总节点数** | 8 个 | 5 个 |
| **Planner** | 3 子节点 | 1 节点（interrupt 循环） |
| **Coder** | 5 子节点 | 1 节点（内含 run_loop） |
| **Cartographer** | 5 子节点 | 删除 |
| **Manager** | 2 子节点 | 1 节点（response_format） |
| **Reviewers** | 3 节点 | 1 节点（复用） |
| **Reporter** | 1 节点 | 1 节点（不变） |

---

## 二、Planner — 交互式任务规划

### 2.1 设计原则

**不是让 LLM 猜用户意图，而是让 LLM 识别"当前缺什么信息"，然后问。下一步只在前一步信息完整时才走。**

三条原则：

1. **信息汇聚后再判断**：意图分析和资源盘点独立收集，在综合规划节点汇合。不做"先分类再锁死"的单向传递。
2. **缺信息就问，不猜**：意图模糊 → 暂停问用户。数据不足 → 暂停请用户上传。方案不确认 → 暂停等用户同意。
3. **每一步都有 gate**：节点产出 → gate 检查（LLM 判断）→ 通过则前进 / 不通过则进入交互节点暂停。

### 2.2 图结构

```
用户输入
    │
    ▼
┌──────────────────┐
│ ① IntentAnalyzer │  意图拆解：做什么、产出什么、涉及哪些 GIS 操作
└────────┬─────────┘
         │
    ┌────▼────┐  ❓ 意图澄清
    │ intent  │──→ "你的需求还没完全确定。补充一下？"
    │  gate   │    "火锅 → 想分析附近火锅店分布？最大距离多少？"
    └────┬────┘
         │ (CLEAR)
    ┌────▼───────────┐
    │ ② ResourceInv   │  资源盘点：数据清单、工具清单、Agent 清单
    └────────┬────────┘
         │
    ┌────▼────┐  ❓ 数据协商
    │  data   │──→ "缺路网数据（需 {道路等级, 限速}）。你有吗？"
    │  gate   │    "人口数据是 2019 年的，有更新的吗？"
    └────┬────┘
         │ (READY)
    ┌────▼────────────┐
    │ ③ FeasibilityPl │  综合判断：意图 + 资源 + 用户补充 → 能不能做？怎么做？
    └────────┬────────┘
         │
    ┌────▼────┐  ❓ 方案确认
    │  plan   │──→ "计划分 3 步：①分析 ②绑图 ③报告。确认执行？"
    │  gate   │    "第 2 步用 IDW 插值，要换克里金吗？"
    └────┬────┘
         │ (OK)
    传给 Manager 调度
```

### 2.3 核心机制：interrupt() + Command(resume=...)

LangGraph 的 `interrupt()` 在节点内暂停图执行，把问题抛给外部。所有状态通过 checkpointer 保存，`resume` 后从断点继续：

```python
from langgraph.types import interrupt, Command
from langgraph.checkpoint.memory import InMemorySaver

# ── 交互点 1：意图澄清 ──
def intent_gate(state: PlanState) -> str:
    """检查用户意图是否需要澄清"""
    check = llm.invoke([
        SystemMessage("判断意图是否清晰明确。模糊或非 GIS 则返回 NEED_CLARIFY。"),
        HumanMessage(content=state["intent_report"]),
    ])
    return "ask_user" if "NEED_CLARIFY" in check.content else "continue"


def ask_intent_clarification(state: PlanState) -> dict:
    """暂停，向用户提问"""
    response = interrupt({
        "stage": "intent_clarification",
        "message": "你的需求我还不太确定。能补充：想分析什么？有什么数据？预期产出格式？",
        "original_input": state["messages"][-1].content,
    })
    return {"messages": [HumanMessage(content=str(response))]}


# ── 交互点 2：数据协商 ──
def data_gate(state: PlanState) -> str:
    """检查数据是否满足任务要求"""
    check = llm.invoke([
        SystemMessage("判断数据是否足以执行任务。缺少关键数据返回 NEED_DATA，否则 READY。"),
        HumanMessage(content=f"意图: {state['intent_report']}\n资源: {state['resource_report']}"),
    ])
    return "ask_data" if "NEED_DATA" in check.content else "continue"


def ask_missing_data(state: PlanState) -> dict:
    """暂停，请用户上传缺失数据"""
    request = interrupt({
        "stage": "data_request",
        "message": "当前数据不足以完成分析。请上传缺失数据，或回复 'skip' 跳过。",
        "missing": state.get("data_gap_report", ""),
    })
    return {"user_supplement": request}


# ── 交互点 3：方案确认 ──
def plan_gate(state: PlanState) -> str:
    """是否让用户确认方案"""
    return "confirm"  # 始终确认；也可以根据任务复杂度条件化


def ask_plan_confirmation(state: PlanState) -> dict:
    """暂停，请用户确认或修改方案"""
    approval = interrupt({
        "stage": "plan_confirmation",
        "plan": state["feasibility_plan"],
        "message": "以上是执行计划，回复 'ok' 确认，或提出修改意见。",
    })
    if str(approval).lower() != "ok":
        return {"messages": [HumanMessage(content=f"修改计划: {approval}")]}
    return {}
```

### 2.4 图组装

```python
from langgraph.graph import StateGraph, START, END

def build_interactive_planner():
    builder = StateGraph(PlanState)

    builder.add_node("intent_analyzer", intent_analyzer)
    builder.add_node("ask_intent", ask_intent_clarification)
    builder.add_node("resource_inventory", resource_inventory)
    builder.add_node("ask_data", ask_missing_data)
    builder.add_node("feasibility_planner", feasibility_planner)
    builder.add_node("ask_plan_confirm", ask_plan_confirmation)

    builder.add_edge(START, "intent_analyzer")
    builder.add_conditional_edges("intent_analyzer", intent_gate, {
        "ask_user": "ask_intent",
        "continue": "resource_inventory",
    })
    builder.add_edge("ask_intent", "intent_analyzer")

    builder.add_conditional_edges("resource_inventory", data_gate, {
        "ask_data": "ask_data",
        "continue": "feasibility_planner",
    })
    builder.add_edge("ask_data", "resource_inventory")

    builder.add_conditional_edges("feasibility_planner", plan_gate, {
        "confirm": "ask_plan_confirm",
        "continue": END,
    })
    builder.add_edge("ask_plan_confirm", "feasibility_planner")

    return builder.compile(checkpointer=InMemorySaver())
```

### 2.5 外部调用循环

```python
def run_with_interaction(graph, config, user_input):
    """检测 interrupt → 展示给用户 → 用户回答 → resume"""

    state = {"messages": [HumanMessage(content=user_input)]}

    while True:
        graph.invoke(state, config)

        snapshot = graph.get_state(config)
        if not snapshot.interrupts:
            return graph.get_state(config).values  # 无中断，完成

        interrupt_data = snapshot.interrupts[0].value
        print(f"\n[{interrupt_data['stage']}] {interrupt_data['message']}")
        user_response = input("> ")

        state = Command(resume=user_response)
```

---

## 三、Coder — Aider 风格执行循环

> **重要澄清**：Coder 不使用 LangGraph ReAct Agent（tool calling 方式），而是直接借鉴 aider 的执行循环（editblock 格式 + 直接循环）。

### 3.1 为什么借鉴 Aider 而不是 ReAct Agent

**两种范式对比**：

| 方式 | 机制 | 循环控制 | 编辑格式 |
|------|------|----------|----------|
| **Aider** | LLM 输出文本 → 解析 editblock → 应用修改 | while 循环（手写） | `<<<<<< ... >>>>>>` |
| **ReAct Agent** | LLM 输出 tool_calls → 执行工具 → 返回结果 | LangGraph 自动循环 | JSON tool_calls |

**选择 Aider 的原因**：

1. **成熟的编辑格式**：editblock 格式经过大量验证，精确匹配替换更可靠
2. **无 tool calling 依赖**：即使模型不支持 tool calling 也能用
3. **简洁直接**：aider 的 run_loop 约 100 行核心代码，易于理解和定制
4. **GIS 规则可嵌入**：直接修改 prompt，加入 GIS 规则

**不选择 ReAct Agent 的原因**：

1. ReAct 的 tool calling 要求 LLM 输出 JSON 格式，editblock 是文本格式
2. edit_file 工具本质是"精确匹配替换"，更适合 editblock 语义
3. ReAct 的循环是框架控制的，aider 的循环可以更灵活定制

### 3.2 Aider 执行循环机制

aider 的核心是一个简单的 while 循环：

```python
# aider/coders/base_coder.py 核心逻辑（简化）

def run(task: str):
    messages = [system_prompt, user_message(task)]
    
    while True:
        # 1. 调用 LLM（无 tool calling）
        response = llm.invoke(messages)
        
        # 2. 解析 editblock 格式
        edits = parse_editblocks(response.content)
        
        # 3. 无编辑 → 完成
        if not edits:
            break
        
        # 4. 应用编辑（精确匹配替换）
        for edit in edits:
            apply_edit(edit)
        
        # 5. 执行代码
        result = execute_python(script_path)
        
        # 6. 如果报错，加入错误信息继续循环
        if result.error:
            messages.append({"role": "user", "content": f"Error: {result.error}"})
            continue
        
        # 7. 成功 → 可以结束或继续
        break
    
    return output_files
```

**循环示意**：

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                          Coder 执行循环（借鉴 aider）                          │
│                                                                               │
│   输入：task（任务描述）                                                        │
│       │                                                                        │
│       ▼                                                                        │
│   ┌─────────────────────────────────────────────────────────────────────────┐ │
│   │ messages = [system_prompt (GIS规则), user_message (task)]               │ │
│   └─────────────────────────────────────────────────────────────────────────┘ │
│       │                                                                        │
│       ▼                                                                        │
│   ┌───────────────────── while True ─────────────────────┐                   │
│   │                                                       │                   │
│   │   ① LLM 调用                                          │                   │
│   │       response = llm.invoke(messages)                 │                   │
│   │       content = response.content                      │                   │
│   │                                                       │                   │
│   │   ② 解析 editblock                                    │                   │
│   │       edits = parse_editblocks(content)               │                   │
│   │       格式：                                           │                   │
│   │       <<<<<<                                           │                   │
│   │       filename                                         │                   │
│   │       -------                                          │                   │
│   │       old_code (精确匹配)                              │                   │
│   │       =======                                          │                   │
│   │       new_code                                         │                   │
│   │       >>>>>>                                           │                   │
│   │                                                       │                   │
│   │   ③ 无编辑 → break（完成）                             │                   │
│   │                                                       │                   │
│   │   ④ 应用编辑                                           │                   │
│   │       for edit in edits:                              │                   │
│   │           file.replace(old, new)  # 精确匹配替换        │                   │
│   │                                                       │                   │
│   │   ⑤ 执行代码                                           │                   │
│   │       result = execute_python(coder/main.py)          │                   │
│   │                                                       │                   │
│   │   ⑥ 报错？                                             │                   │
│   │       if error:                                        │                   │
│   │           messages.append(error)                      │                   │
│   │           continue ←─────────────────┐                │                   │
│   │       else:                           │                │                   │
│   │           break ←─────────────────────┼────────────────┘                   │
│   │                                       │                                    │
│   └───────────────────────────────────────┼────────────────────────────────────┘
│                                           │                                    │
│                                           ▼                                    │
│   输出：output_files (shp/geojson/tif/png/csv)                                │
│                                                                               │
└─────────────────────────────────────────────────────────────────────────────┘
```

### 3.3 editblock 格式详解

**editblock 格式定义**（来自 aider）：

```
<<<<<<
{filename}
-------
{exact existing code to find (必须精确匹配)}
=======
{new or replacement code}
>>>>>>
```

**示例**：

```
<<<<<<
coder/analysis.py
-------
gdf = gpd.read_file("data.shp")
=======
gdf = gpd.read_file("data.shp")
gdf = gdf.to_crs("EPSG:5070")  # 等积投影
gdf["area_km2"] = gdf.geometry.area / 1e6
>>>>>>
```

**解析逻辑**（约 50 行，从 aider 复制）：

```python
# parsers/editblock.py

import re
from typing import List, Tuple

EDITBLOCK_PATTERN = r"""
<<<<<<\s*
(.+?)           # filename
\s*^-------\s*
(.*?)           # original (search block)
^=======\s*
(.*?)           # replacement
>>>>>>\s*
"""

def parse_editblocks(content: str) -> List[Tuple[str, str, str]]:
    """
    解析 LLM 输出中的 editblock
    
    Returns:
        List of (filename, original, replacement)
    """
    pattern = re.compile(EDITBLOCK_PATTERN, re.MULTILINE | re.DOTALL)
    return pattern.findall(content)
```

### 3.4 执行流程示例

以"读取 Shapefile，计算各县面积，输出 GeoJSON"为例：

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                              第一次循环                                        │
│                                                                                │
│  LLM 输出：                                                                     │
│  <<<<<<                                                                        │
│  coder/area_calc.py                                                            │
│  -------                                                                       │
│  (空，新建文件)                                                                  │
│  =======                                                                       │
│  import geopandas as gpd                                                       │
│  gdf = gpd.read_file("data/county.shp")                                        │
│  gdf = gdf.to_crs("EPSG:5070")  # 等积投影                                      │
│  gdf["area_km2"] = gdf.geometry.area / 1e6                                     │
│  gdf.to_file("coder/result.geojson", driver="GeoJSON")                         │
│  print("Done")                                                                 │
│  >>>>>>                                                                        │
│                                                                                │
│  解析：1 个编辑 → 创建 coder/area_calc.py                                        │
│  执行：python coder/area_calc.py                                                │
│  结果：ModuleNotFoundError: No module named 'geopandas'                         │
│                                                                                │
│  ┌────────────────────────────────────────────────────────────────────────────┐│
│  │ messages.append({"role": "user", "content": "Error: ModuleNotFoundError"}) ││
│  └────────────────────────────────────────────────────────────────────────────┘│
│                                                                                │
│                              continue → 第二次循环                              │
└──────────────────────────────────────────────────────────────────────────────┘

┌──────────────────────────────────────────────────────────────────────────────┐
│                              第二次循环                                        │
│                                                                                │
│  LLM 输出：                                                                     │
│  <<<<<<                                                                        │
│  coder/area_calc.py                                                            │
│  -------                                                                       │
│  import geopandas as gpd                                                       │
│  =======                                                                       │
│  try:                                                                          │
│      import geopandas as gpd                                                   │
│  except ImportError:                                                           │
│      import subprocess                                                         │
│      subprocess.run(["pip", "install", "geopandas"])                           │
│      import geopandas as gpd                                                   │
│  >>>>>>                                                                        │
│                                                                                │
│  解析：1 个编辑 → 修改 coder/area_calc.py                                        │
│  执行：python coder/area_calc.py                                                │
│  结果：Done                                                                     │
│                                                                                │
│  无报错 → break → 完成                                                          │
└──────────────────────────────────────────────────────────────────────────────┘

最终产出：coder/result.geojson
```

### 3.5 GIS 定制的 System Prompt

```python
# prompts/coder.py

GIS_CODER_SYSTEM_PROMPT = """
You are a GIS spatial analysis code executor.

Working directory: {working_dir}

## Edit Format

When you need to create or modify files, output in this EXACT format:

<<<<<<
{relative_path}
-------
{exact existing code to find (if modifying existing file)}
=======
{new or replacement code}
>>>>>>

For NEW files, omit the search block (just filename + replacement).

## GIS Rules (IMPORTANT)

1. **Projection**:
   - Area calculations MUST use equal-area projection
   - North America: EPSG:5070 (Albers)
   - China: EPSG:4547 (CGCS2000)
   - Check CRS first: `gdf.crs`

2. **Vector Operations**:
   - Use GeoPandas: `import geopandas as gpd`
   - Buffer: `gdf.buffer(distance)`
   - Area: `gdf.geometry.area` (after projecting!)

3. **Raster Operations**:
   - Use rasterio: `import rasterio`
   - CRS: `src.crs`

4. **Output**:
   - Save to `coder/` directory
   - Vectors: `.shp`, `.geojson`, `.gpkg`
   - Rasters: `.tif`
   - Tables: `.csv`
   - Images: `.png`, `.html` (matplotlib/folium)

5. **Visualization**:
   - Use matplotlib: `import matplotlib.pyplot as plt`
   - Save with: `plt.savefig('coder/output.png', dpi=300)`
   - Interactive maps: use folium

## Workflow

1. Check existing files with glob_files (if available)
2. Understand GIS data: check CRS, fields, extent
3. Write code with editblock format
4. Code will be executed automatically
5. If error, fix and retry
"""
```

### 3.6 Coder 节点实现

```python
# agents/coder.py

from parsers.editblock import parse_editblocks
from tools.file_tools import edit_file, write_file, glob_files
from tools.code_tools import execute_python
from tools.gis_tools import read_gis_metadata
from prompts.coder import GIS_CODER_SYSTEM_PROMPT
from model.llm import create_llm

def coder_node(state: State) -> dict:
    """
    Coder 节点：执行 aider 风格循环
    
    注意：这不是 LangGraph ReAct Agent，
    而是借鉴 aider 的直接循环 + editblock 格式。
    """
    
    llm = create_llm("CODE_LLM")
    working_dir = state["working_dir"]
    task = state["current_task"]
    
    messages = [
        {"role": "system", "content": GIS_CODER_SYSTEM_PROMPT.format(working_dir=working_dir)},
        {"role": "user", "content": task},
    ]
    
    max_iterations = 10
    output_files = []
    errors = []
    
    for i in range(max_iterations):
        # ① 调用 LLM
        response = llm.invoke(messages)
        content = response.content
        
        # ② 解析 editblock
        edits = parse_editblocks(content)
        
        # ③ 无编辑 → 完成
        if not edits:
            output_files = list(Path(working_dir, "coder").glob("*"))
            break
        
        # ④ 应用编辑
        for filename, old, new in edits:
            if old.strip():  # 修改现有文件
                result = edit_file(f"{working_dir}/{filename}", old, new)
            else:  # 新建文件
                result = write_file(f"{working_dir}/{filename}", new)
            messages.append({"role": "assistant", "content": content})
            messages.append({"role": "user", "content": result})
        
        # ⑤ 执行代码
        exec_result = execute_python(f"{working_dir}/coder/main.py")
        
        # ⑥ 报错 → 循环修复
        if exec_result.error:
            errors.append(exec_result.error)
            messages.append({"role": "user", "content": f"Error: {exec_result.error}"})
            continue
    
    return {
        "output_files": [f.name for f in output_files],
        "messages": [AIMessage(content=f"完成: {output_files}", name="Coder")],
        "errors": errors,
    }
```

### 3.7 代码执行沙箱决策

**决策：使用 subprocess 直接执行（与 aider 一致）**

#### 为什么选择 subprocess？

| 场景 | 做法 |
|------|------|
| **开发工具/内网部署** | subprocess（像 aider）✅ |
| **SaaS/多租户/生产服务** | Docker/hydra-sandbox |

**GeoAgent 定位**：内网部署，用户自己用，不是 SaaS 多租户。

#### aider 的做法

aider 的 `/run` 和 `/test` 命令直接 `subprocess.run()` 在主机上执行，**无任何隔离**：

```python
# aider 的执行方式
result = subprocess.run(command, shell=True, capture_output=True)
```

原因：
1. aider 是开发工具，用户自己在终端里跑
2. 用户可控，看着 LLM 生成的代码确认才执行
3. 简单优先，核心价值是 editblock + 循环，不是沙箱

#### GeoAgent Coder 实现（同样做法）

```python
# tools/code_tools.py

import subprocess
import tempfile
from pathlib import Path

def execute_python(code: str, timeout: int = 60) -> dict:
    """
    执行 Python 代码（与 aider 一致：subprocess 直接执行）
    
    无容器隔离，在临时目录中执行。
    适用于开发工具、内网部署场景。
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        script = Path(tmpdir) / "script.py"
        script.write_text(code)
        
        try:
            result = subprocess.run(
                ["python", str(script)],
                capture_output=True,
                timeout=timeout,
                cwd=tmpdir
            )
            return {
                "stdout": result.stdout.decode(),
                "stderr": result.stderr.decode(),
                "success": result.returncode == 0
            }
        except subprocess.TimeoutExpired:
            return {
                "stdout": "",
                "stderr": f"Timeout ({timeout}s)",
                "success": False
            }

def execute_python_file(file_path: str, timeout: int = 60) -> dict:
    """执行 Python 文件"""
    try:
        result = subprocess.run(
            ["python", file_path],
            capture_output=True,
            timeout=timeout,
            cwd=Path(file_path).parent
        )
        return {
            "stdout": result.stdout.decode(),
            "stderr": result.stderr.decode(),
            "success": result.returncode == 0
        }
    except subprocess.TimeoutExpired:
        return {
            "stdout": "",
            "stderr": f"Timeout ({timeout}s)",
            "success": False
        }
```

**就这么简单，约 30 行代码。**

#### 如果后续需要更强隔离

当部署到 SaaS 或多租户环境时，可替换为 Docker 实现：

```python
# 可选：Docker 沙箱（生产环境）
import docker

def execute_python_docker(code: str, timeout: int = 60) -> dict:
    client = docker.from_env()
    container = client.containers.run(
        "gis-python:latest",  # 预构建 GIS 镜像
        command=f"python -c '{code}'",
        mem_limit="256m",
        network_disabled=True,
        timeout=timeout,
        remove=True
    )
    return {"stdout": container.decode(), "success": True}
```

**迁移成本**：
- 构建自定义 GIS 镜像（含 GDAL/geopandas）：1-2 小时
- 替换 `execute_python` 实现：30 分钟
- 测试验证：1 小时

**建议**：先用 subprocess，后续需要再加 Docker。

### 3.8 关键区别总结

| 维度 | LangGraph ReAct Agent | Aider 执行循环（本次采用） |
|------|----------------------|-------------------------|
| **LLM 输出格式** | JSON tool_calls | 文本 + editblock |
| **循环控制** | LangGraph 框架自动 | 手写 while 循环 |
| **编辑方式** | 调用 edit_file 工具 | 解析 editblock 后应用 |
| **状态管理** | State schema | 简单 messages list |
| **框架依赖** | LangGraph | 无框架依赖（约 200 行代码） |
| **GIS 定制** | 需在 prompt + 工具层 | 直接修改 prompt |
| **适用模型** | 需要 tool calling 支持 | 所有模型都能用 |

---

## 四、Manager + Reviewer — 调度与质量保障

Manager 和 Reviewer 保持现有设计，不做结构性改动：

| 组件 | 职责 | 是否改动 |
|------|------|----------|
| **Manager** | 读取 Planner 方案 → 按顺序分发子任务 → JSON 格式指定下一步 Agent | 不变 |
| **CodeReviewer** | 检查 Coder 产出文件是否存在 | 不变 |
| **MapReviewer** | 检查 Cartographer 图片是否生成 | 不变 |
| **ReportReviewer** | 检查 Reporter 文档是否完整 | 不变 |
| **Reporter** | 查询所有中间产出 → 写 Markdown 报告 | 不变 |

Reviewer 判断结果：
- `CONTINUE` → 回到 Manager 分发下一个子任务
- `REVISION` → Manager 重新派同一个 Agent 返工
- Manager 判断所有子任务完成 → `FINISH` → `END`

---

## 五、工具层

### 5.1 新增工具

当前工具集缺乏文件搜索和内容搜索能力，Agent 找文件、查代码片段效率低。新增三个工具：

```python
import os
import subprocess
import glob as glob_module
from pydantic import BaseModel, Field
from langchain_core.tools import tool


class ReadFileInput(BaseModel):
    path: str = Field(description="文件路径，相对于工作目录")


@tool(args_schema=ReadFileInput)
def read_file(path: str) -> str:
    """读取文件内容"""
    full_path = os.path.join(WORKING_DIRECTORY, path)
    with open(full_path, "r", encoding="utf-8") as f:
        return f.read()


class WriteFileInput(BaseModel):
    path: str = Field(description="文件路径")
    content: str = Field(description="文件内容")


@tool(args_schema=WriteFileInput)
def write_file(path: str, content: str) -> str:
    """写入文件。目录不存在时自动创建"""
    full_path = os.path.join(WORKING_DIRECTORY, path)
    os.makedirs(os.path.dirname(full_path), exist_ok=True)
    with open(full_path, "w", encoding="utf-8") as f:
        f.write(content)
    return f"已保存: {path}"


class EditFileInput(BaseModel):
    path: str = Field(description="文件路径")
    old: str = Field(description="要替换的内容（精确匹配）")
    new: str = Field(description="替换为的内容")


@tool(args_schema=EditFileInput)
def edit_file(path: str, old: str, new: str) -> str:
    """替换文件中的指定内容"""
    full_path = os.path.join(WORKING_DIRECTORY, path)
    with open(full_path, "r", encoding="utf-8") as f:
        content = f.read()
    if old not in content:
        return f"未找到要替换的内容"
    with open(full_path, "w", encoding="utf-8") as f:
        f.write(content.replace(old, new))
    return f"已修改: {path}"


class RunPythonInput(BaseModel):
    cmd: str = Field(description="Python 命令，如 'python script.py'")


@tool(args_schema=RunPythonInput)
def run_python(cmd: str) -> str:
    """执行 Python 命令或文件，返回 stdout + stderr"""
    result = subprocess.run(
        cmd, shell=True, capture_output=True,
        cwd=WORKING_DIRECTORY, encoding="utf-8", errors="ignore",
    )
    output = result.stdout + result.stderr
    return output if output else "(无输出)"


class GlobInput(BaseModel):
    pattern: str = Field(description="Glob 模式，如 '**/*.shp' 或 'coder/*.py'")


@tool(args_schema=GlobInput)
def glob_files(pattern: str) -> str:
    """按文件名模式搜索文件"""
    matches = glob_module.glob(
        os.path.join(WORKING_DIRECTORY, pattern), recursive=True
    )
    relative = [os.path.relpath(m, WORKING_DIRECTORY) for m in matches]
    return "\n".join(relative) if relative else "未找到匹配文件"


class GrepInput(BaseModel):
    pattern: str = Field(description="搜索模式")
    path: str = Field(default=".", description="搜索路径")


@tool(args_schema=GrepInput)
def grep_content(pattern: str, path: str = ".") -> str:
    """在文件内容中搜索匹配行"""

    # 跨平台：优先用 ripgrep，否则用 findstr (Windows) / grep (Unix)
    result = subprocess.run(
        ["rg", "-n", pattern, path],
        capture_output=True, encoding="utf-8", cwd=WORKING_DIRECTORY
    )
    return result.stdout if result.stdout else "未找到匹配内容"
```

### 5.2 现有工具复用

| 工具 | 来源 | 用途 |
|------|------|------|
| `read_gis_metadata` | `gis_tools.py` | 读取矢量/栅格元信息（CRS、字段、范围） |
| `read_document` | `doc_tools.py` | 读取 Markdown 文档 |
| `write_document` | `doc_tools.py` | 写 Markdown 文档 |
| `execute_code_file` | `code_tools.py` | 执行完整 Python 文件 |

---

## 六、主图组装

```python
from langgraph.graph import StateGraph
from langgraph.checkpoint.memory import InMemorySaver

def build_graph():
    builder = StateGraph(State)

    # Planner — 交互式
    builder.add_node("Planner", build_interactive_planner())

    # Manager — 不变
    builder.add_node("Manager", create_manager_agent(model, tools, members))

    # Workers — ReAct Agent
    builder.add_node("Coder",
        create_coder_agent(model, working_directory))
    builder.add_node("Cartographer",
        create_cartographer_agent(model, working_directory))
    builder.add_node("Reporter",
        create_reporter_agent(model, tools))  # 不变

    # Reviewers — 不变
    builder.add_node("CodeReviewer", code_reviewer_node)
    builder.add_node("MapReviewer", map_reviewer_node)
    builder.add_node("ReportReviewer", report_reviewer_node)

    # 边
    builder.add_edge(START, "Planner")
    builder.add_edge("Planner", "Manager")
    builder.add_conditional_edges("Manager", process_router, {
        "Coder": "Coder",
        "Cartographer": "Cartographer",
        "Reporter": "Reporter",
        "FINISH": END,
    })

    builder.add_edge("Coder", "CodeReviewer")
    builder.add_edge("Cartographer", "MapReviewer")
    builder.add_edge("Reporter", "ReportReviewer")

    for reviewer in ["CodeReviewer", "MapReviewer", "ReportReviewer"]:
        builder.add_conditional_edges(reviewer, quality_review_router, {
            "CONTINUE": "Manager",
            "REVISION": "Manager",
        })

    return builder.compile(
        checkpointer=InMemorySaver(),
        recursion_limit=30,
    )
```

---

## 七、实施计划

### Phase 1：工具层增强（1-2 天）

- 实现 `read_file`、`write_file`、`edit_file`、`glob_files`、`grep_content`
- 所有工具用 Pydantic `args_schema` 定义参数
- 单元测试覆盖每个工具

### Phase 2：Coder ReAct 改造（2-3 天）

- 实现 `create_coder_agent()`，用 `create_agent` 替 5 节点子图
- 修改主图 Coder 节点注册
- 用 5-10 个简单 GIS 任务验证执行循环效果
- 对比改造前后的代码执行成功率

### Phase 3：Cartographer ReAct 改造（1-2 天）

- 实现 `create_cartographer_agent()`
- 修改主图 Cartographer 节点注册
- 验证图表生成效果

### Phase 4：Planner 交互式改造（2-3 天）

- 实现 `intent_analyzer`、`resource_inventory`、`feasibility_planner`
- 实现 3 个 gate + 对应的 interrupt 节点
- 实现外部调用循环 `run_with_interaction()`
- 测试：模糊输入 → 澄清 → 补充数据 → 确认方案 的完整流程

### Phase 5：集成测试（2-3 天）

- 用 benchmark 数据集批量测试
- 统计端到端成功率
- 评估 token 消耗变化
- 记录问题，调优 Prompt

---

## 八、收益与风险

### 收益

| 维度 | 改进 |
|------|------|
| **调试能力** | 从"LLM 单次推理建议"变为"跑→报错→改→再跑"真实循环 |
| **用户交互** | Planner 可在意图澄清、数据协商、方案确认三个节点暂停交互 |
| **容错性** | 意图分类不再是单点故障；每个 gate 检查不通过就暂停，不硬推 |
| **灵活性** | Coder/Cartographer 自主决定调用什么工具、调用几次，不再走固定流程 |
| **架构复杂度** | Coder 5 节点 → 1 个 ReAct Agent，Cartographer 同样 |
| **工具能力** | 新增 glob、grep、edit_file 三项搜索和编辑能力 |

### 风险

| 风险 | 缓解措施 |
|------|----------|
| ReAct Agent 循环次数不确定 | 设置 `recursion_limit=20`，3 步前注入剩余步数提醒 |
| 强模型依赖（需 Claude Opus / GPT-4o 级别） | 弱模型降级为单次代码生成 + 手动执行 |
| `run_python` 允许执行任意代码 | 限制工作目录、添加超时、生产环境用 Docker 沙箱 |
| Planner 交互过多影响体验 | 交互点 3（方案确认）可设为可选；简单任务跳过 |
| `interrupt` 依赖 checkpointer | 使用 SqliteSaver 或 PostgresSaver 替代 InMemorySaver |

---

## 九、参考资料

- LangGraph 官方文档：<https://langchain-ai.github.io/langgraph/>
- `create_agent` API 参考：<https://reference.langchain.com/python/langchain/agents/factory/create_agent>
- LangGraph interrupt / human-in-the-loop：<https://langchain-ai.github.io/langgraph/how-tos/human_in_the_loop/>
- Pydantic `BaseModel` 工具参数：<https://docs.pydantic.dev/latest/concepts/models/>
