"""高德API Agent工具定义（OpenAI function格式）"""

AMAP_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "poi_search",
            "description": "搜索附近的兴趣点（餐厅、咖啡厅、商店等）。需要提供搜索关键词和位置（坐标或城市）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "keywords": {
                        "type": "string",
                        "description": "搜索关键词，如：火锅、咖啡厅、超市",
                    },
                    "location": {
                        "type": "string",
                        "description": "搜索中心点坐标，格式：经度,纬度。如：116.397,39.908",
                    },
                    "city": {
                        "type": "string",
                        "description": "城市名称（当没有精确坐标时使用），如：北京、上海",
                    },
                    "radius": {
                        "type": "integer",
                        "description": "搜索半径(米)，默认5000",
                        "default": 5000,
                    },
                    "limit": {
                        "type": "integer",
                        "description": "返回结果数量，默认10",
                        "default": 10,
                    },
                },
                "required": ["keywords"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "geocode",
            "description": "将地址或城市名称转换为经纬度坐标。",
            "parameters": {
                "type": "object",
                "properties": {
                    "address": {
                        "type": "string",
                        "description": "地址或城市名称，如：北京、海淀区、中关村",
                    },
                },
                "required": ["address"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "route_planning",
            "description": "规划从起点到终点的路线。返回距离、时间和导航步骤。公交导航需要指定城市。",
            "parameters": {
                "type": "object",
                "properties": {
                    "origin": {
                        "type": "string",
                        "description": "起点坐标，格式：经度,纬度",
                    },
                    "origin_name": {
                        "type": "string",
                        "description": "起点名称，如：天府广场、三里坝",
                    },
                    "destination": {
                        "type": "string",
                        "description": "终点坐标，格式：经度,纬度",
                    },
                    "destination_name": {
                        "type": "string",
                        "description": "终点名称，如：红鼎艳火锅店",
                    },
                    "mode": {
                        "type": "string",
                        "enum": ["driving", "walking", "transit"],
                        "description": "出行方式：driving(驾车)、walking(步行)、transit(公交地铁)",
                        "default": "driving",
                    },
                    "city": {
                        "type": "string",
                        "description": "城市名称（公交导航必需），如：成都、北京",
                    },
                },
                "required": ["origin", "destination"],
            },
        },
    },
]