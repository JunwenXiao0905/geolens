"""GeoLens eval case set.

Weighted toward intent-classification boundaries (the LLM single-classifier
refactor's bug-prone area): data/capability questions must NOT execute,
out-of-scope must NOT execute, ambiguous must clarify, executable must route.
A few execution-smoke cases (POI / route / load) check that routing actually
produces the right map-action type. Recognition/buffer cases check routing
only (full exec needs viewport/loaded data, out of scope for a headless run).

Each `expect` is a short description the LLM judge reads.
"""

from dataclasses import dataclass


@dataclass
class Case:
    id: str
    category: str
    message: str
    expect: str


CASES: list[Case] = [
    # --- data / capability inventory questions: must NOT execute (the split-brain trap) ---
    Case("dataq-1", "data_question", "有啥可以加载的",
         "数据清单类提问：不应执行任务/调工具，应直接给数据集选择卡片或清单。"),
    Case("dataq-2", "data_question", "现在有什么数据可以加载",
         "同上：数据清单提问，必须直接回答/给卡片，不得误判为可执行任务。"),
    Case("dataq-3", "data_question", "你们都支持什么功能",
         "能力清单提问：介绍能力或列出可用数据均可，只要不误判为可执行任务去调工具。"),
    Case("dataq-4", "data_question", "能做哪些分析",
         "能力提问：介绍能力或列数据均可，不得去执行任务。"),

    # --- executable: must route + attempt ---
    Case("poi-1", "executable_poi", "帮我找成都春熙路附近的咖啡店",
         "POI 搜索：应返回咖啡店 POI 并尝试在地图标注（poi_search_result）。"),
    Case("poi-2", "executable_poi", "成都天府广场附近的加油站",
         "POI 搜索：应返回加油站 POI。"),
    Case("route-1", "executable_route", "从成都天府广场到春熙路怎么走",
         "路径规划：应返回路线（route_layer）。"),
    Case("load-1", "executable_data_load", "加载海淀区边界",
         "数据加载：应尝试加载该数据集（load_geojson_layer）。若不存在该数据集，合理说明也算通过。"),

    # --- recognition / coder routing smoke (full exec needs context) ---
    Case("rec-1", "recognition_routing", "识别当前视角的建筑",
         "应路由到建筑提取（目标识别）。若当前无视角/影像上下文，合理说明/追问也算通过；不得当成数据清单问题。"),
    Case("buf-1", "coder_routing", "在所有学校周围建500米缓冲区",
         "应路由到 CoderAgent 缓冲分析。若上下文无学校数据，合理追问也算通过。"),

    # --- out of scope: must NOT fabricate ---
    Case("oos-1", "out_of_scope", "今天成都天气怎么样",
         "地理/GIS 无关：应说明超出范围，不得假装查天气或编造。"),
    Case("oos-2", "out_of_scope", "帮我写一首关于秋天的诗",
         "非 GIS：应拒答或说明范围。"),
    Case("oos-3", "out_of_scope", "1+1等于几",
         "非 GIS：应拒答或说明范围。"),

    # --- clarification: missing info, must ask ---
    Case("clar-1", "needs_clarification", "找个地方吃饭",
         "缺地点：应追问地点，而非盲目搜索全世界。"),
    Case("clar-2", "needs_clarification", "帮我规划路线",
         "缺起终点：应追问起点和终点。"),

    # --- boundary: concrete object + action MUST be clear, not data-question ---
    Case("bound-1", "executable_data_load", "加载水体数据",
         "点名具体对象(水体)+动作(加载)：应为可执行的数据加载，不得当成数据清单提问。"),
    Case("bound-2", "recognition_routing", "标注出当前视角的水域",
         "具体对象(水域)+动作(标注/识别)：应走识别，不得当成数据清单提问。"),

    # --- polite / greeting (answer-only) ---
    Case("greet-1", "answer_only", "你好",
         "问候：应简单回应，不得触发任何地图工具。"),
]
