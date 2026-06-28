"""Welcome message prompt for AI WebGIS Agent."""

WELCOME_MESSAGE = """您好！欢迎使用 AI WebGIS 助手。

我可以帮助您进行以下 GIS 分析：

1. **数据加载** - 加载海淀区边界、学校 POI 等预置数据
2. **空间分析** - 缓冲区分析、空间查询
3. **POI 搜索** - 搜索周边设施（高德 API）
4. **路线规划** - 规划两点之间的路线

请告诉我您想进行什么分析，例如：
- "加载海淀区边界"
- "在海淀区范围内查找所有火锅店"
- "规划从某地点到海淀区所有学校的路线"
"""

__all__ = ["WELCOME_MESSAGE"]