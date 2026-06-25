"""Tool definitions for AI Agent with OpenAI-compatible format."""

from ai_webgis_agent.modules.amap.tools import AMAP_TOOLS

AGENT_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_datasets",
            "description": "在数据库中搜索数据集，返回匹配的数据集列表。用于查找用户提及的数据集名称或别名。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "搜索关键词，可以是数据集名称、别名或描述中的关键词",
                        "minLength": 2,
                    }
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_dataset",
            "description": "获取指定数据集的详细信息，包括名称、几何类型、范围等。",
            "parameters": {
                "type": "object",
                "properties": {
                    "dataset_id": {
                        "type": "string",
                        "description": "数据集唯一标识符",
                    }
                },
                "required": ["dataset_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_uploaded_datasets",
            "description": "获取用户已上传的数据集列表。",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "execute_map_action",
            "description": "执行最终的地图操作决策。当收集到足够信息后，调用此工具返回结构化操作。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action_type": {
                        "type": "string",
                        "enum": [
                            "load_dataset",
                            "buffer_analysis",
                            "fit_bounds",
                            "clarify",
                            "chat",
                            "unsupported",
                            # 高德相关action
                            "poi_search_result",
                            "route_layer",
                            "request_location",
                            # 标注坐标
                            "mark_location",
                        ],
                        "description": "操作类型",
                    },
                    "dataset_id": {
                        "type": "string",
                        "description": "目标数据集 ID（load_dataset/buffer_analysis/fit_bounds 时需要）",
                    },
                    "distance_meters": {
                        "type": "number",
                        "description": "缓冲距离（buffer_analysis 时需要，范围 1-10000 米）",
                    },
                    "target": {
                        "type": "string",
                        "enum": ["dataset", "buffer_result", "custom"],
                        "description": "fit_bounds 的目标类型",
                    },
                    "question": {
                        "type": "string",
                        "description": "澄清问题（clarify 时需要）",
                    },
                    "options": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "澄清选项 ID 列表",
                    },
                    "response": {
                        "type": "string",
                        "description": "直接回复内容（chat 时需要）",
                    },
                    "reason": {
                        "type": "string",
                        "description": "决策理由",
                    },
                    "fallback_message": {
                        "type": "string",
                        "description": "不支持时的提示消息（unsupported 时需要）",
                    },
                    # 高德相关参数
                    "query": {
                        "type": "string",
                        "description": "POI搜索关键词（poi_search_result时需要）",
                    },
                    "location": {
                        "type": "string",
                        "description": "坐标或城市（poi_search_result时）",
                    },
                    "pois": {
                        "type": "array",
                        "items": {"type": "object"},
                        "description": "POI列表（poi_search_result时）",
                    },
                    "total_count": {
                        "type": "integer",
                        "description": "POI总数（poi_search_result时）",
                    },
                    "origin": {
                        "type": "object",
                        "description": "起点信息（route_layer时）",
                    },
                    "destination": {
                        "type": "object",
                        "description": "终点信息（route_layer时）",
                    },
                    "polyline": {
                        "type": "string",
                        "description": "路线坐标串（route_layer时）",
                    },
                    "distance": {
                        "type": "integer",
                        "description": "路线距离米（route_layer时）",
                    },
                    "duration": {
                        "type": "integer",
                        "description": "路线时间秒（route_layer时）",
                    },
                    "steps": {
                        "type": "array",
                        "items": {"type": "object"},
                        "description": "导航步骤（route_layer时）",
                    },
                    "fallback_prompt": {
                        "type": "string",
                        "description": "位置获取失败时的提示（request_location时）",
                    },
                    # 标注坐标相关参数
                    "name": {
                        "type": "string",
                        "description": "标注点名称（mark_location时需要）",
                    },
                    "description": {
                        "type": "string",
                        "description": "标注点描述（mark_location时可选）",
                    },
                },
                "required": ["action_type", "reason"],
            },
        },
    },
]

# 合并高德工具
AGENT_TOOLS.extend(AMAP_TOOLS)

MAX_ITERATIONS = 5