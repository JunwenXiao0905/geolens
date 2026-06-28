"""系统能力共享描述。

Interaction 需求理解 LLM 与 Manager 规划 LLM 共用同一份"系统能做什么"清单,
避免能力描述散落在 prompts/planner.py、prompts/manager.py、catalog.py 多处漂移。

注意:运行时数据集仍由 ``tools.data_tools.get_all_datasets`` 动态注入 Manager 规划
context;此处 ``PRESET_DATASETS`` 仅作 prompt 静态描述(预置数据集的固定清单)。
``PLANNER_SYSTEM_PROMPT`` 里的 "Agent Input 格式规范" 是规划专用的 input 字段细节,
与本文件的概括能力清单侧重点不同,故保留。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class CapabilitySpec:
    """一项系统能力(Agent × task_type)。"""

    agent: str
    task_type: str
    label: str
    description: str
    required_inputs: list[str] = field(default_factory=list)
    example: str = ""


SYSTEM_CAPABILITIES: list[CapabilitySpec] = [
    # AmapAgent —— 在线地图服务(无本地数据依赖)
    CapabilitySpec(
        agent="AmapAgent",
        task_type="poi_search",
        label="POI 搜索",
        description="在线搜索兴趣点(餐饮/博物馆/学校/地铁站等),按城市名或坐标+半径。",
        required_inputs=["keywords", "location"],
        example="找成都的博物馆",
    ),
    CapabilitySpec(
        agent="AmapAgent",
        task_type="geocode",
        label="地理编码",
        description="把地址文本转成经纬度坐标(单点定位/标注)。",
        required_inputs=["address"],
        example="定位天府广场",
    ),
    CapabilitySpec(
        agent="AmapAgent",
        task_type="route",
        label="路线规划",
        description="规划两点间的驾车/步行/公交路线。",
        required_inputs=["origin", "destination"],
        example="从天府广场到春熙路怎么走",
    ),
    # CoderAgent —— 本地空间计算 / 数据加载
    CapabilitySpec(
        agent="CoderAgent",
        task_type="data_export",
        label="加载/导出图层",
        description="加载预置或已上传的 GeoJSON 数据集到地图并导出。",
        required_inputs=["dataset_id"],
        example="加载海淀区边界",
    ),
    CapabilitySpec(
        agent="CoderAgent",
        task_type="buffer_analysis",
        label="缓冲区分析",
        description="对 Point 数据做指定半径缓冲区(需 Point 类型数据)。",
        required_inputs=["dataset_id", "radius"],
        example="给学校做 500 米缓冲区",
    ),
    CapabilitySpec(
        agent="CoderAgent",
        task_type="spatial_query",
        label="空间查询",
        description="空间相交/统计/衍生数据集等真正的空间计算。",
        required_inputs=["dataset_id"],
        example="统计每个区有多少学校",
    ),
    # TargetRecognition —— 影像目标识别(挂在 CoderAgent 下,Manager 确定性路由,不调规划 LLM)
    CapabilitySpec(
        agent="CoderAgent",
        task_type="target_extract_buildings",
        label="建筑物识别",
        description="对当前视角受信影像提取建筑物矢量(需已加载 WHU 影像覆盖图层)。",
        required_inputs=[],
        example="标注这个区域的建筑物",
    ),
    CapabilitySpec(
        agent="CoderAgent",
        task_type="target_segment_water",
        label="水体分割",
        description="对当前视角 NAIP 影像分割水体(需已加载 NAIP 影像覆盖图层)。",
        required_inputs=[],
        example="识别这片区域的水体",
    ),
    CapabilitySpec(
        agent="CoderAgent",
        task_type="target_describe_view",
        label="视角描述",
        description="用 VLM(Moondream)描述/问答当前视角影像内容。",
        required_inputs=[],
        example="描述当前视角里有什么",
    ),
]


PRESET_DATASETS = [
    {"id": "haidian_boundary", "name": "海淀区边界", "geometry_type": "Polygon"},
    {"id": "haidian_school_poi", "name": "海淀区学校 POI", "geometry_type": "Point"},
    {"id": "naip_water_coverage", "name": "NAIP 水体识别影像覆盖", "geometry_type": "Polygon"},
    {"id": "whu_building_coverage", "name": "WHU 建筑物识别影像覆盖", "geometry_type": "Polygon"},
]

# target_* 走 Manager 确定性路由(不调规划 LLM)。Interaction 理解到这些 task_type 时,
# Manager 直接用 _target_plan_from_spec 产 plan。
TARGET_TASK_TYPES = {
    "target_extract_buildings",
    "target_segment_water",
    "target_describe_view",
}

# 所有合法 task_type(单步)+ 多步复合 / 超能力特殊值
TASK_TYPES = [c.task_type for c in SYSTEM_CAPABILITIES] + ["mixed", "unsupported"]


def render_capabilities_for_prompt() -> str:
    """渲染能力清单为 prompt 段落(Interaction 理解 / Manager 规划共用)."""
    lines = ["## 系统能力(Agent × task_type)"]
    for cap in SYSTEM_CAPABILITIES:
        inputs = ", ".join(cap.required_inputs) if cap.required_inputs else "当前视角/已加载图层"
        lines.append(
            f"- [{cap.agent}] {cap.task_type} —— {cap.label}:{cap.description} "
            f"需要: {inputs}。例:“{cap.example}”"
        )
    lines.append("")
    lines.append("## 预置数据集")
    for ds in PRESET_DATASETS:
        lines.append(f"- {ds['id']} —— {ds['name']} ({ds['geometry_type']})")
    return "\n".join(lines)
