"""Tool executor for AI Agent, handling sync/async Repository."""

import asyncio
import json
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ai_webgis_agent.core import RuntimeSettings, get_settings
from ai_webgis_agent.modules.amap import AmapService, AmapAPIError
from ai_webgis_agent.modules.amap.route_cache import store_route

if TYPE_CHECKING:
    from ai_webgis_agent.repositories import DatasetRepository, UploadRepository

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ToolCallResult:
    """Result of a tool execution."""

    tool_call_id: str
    name: str
    result: dict | str
    error: str | None = None


class ToolExecutor:
    """Execute tool calls, handling sync/async Repository."""

    def __init__(
        self,
        dataset_repo: "DatasetRepository",
        uploads: "UploadRepository | None" = None,
        uploaded_dataset_ids: list[str] | None = None,
        settings: RuntimeSettings | None = None,
    ):
        self.dataset_repo = dataset_repo
        self.uploads = uploads
        self.uploaded_dataset_ids = uploaded_dataset_ids or []
        self.settings = settings or get_settings()
        self.amap_service = AmapService(self.settings) if self.settings.amap_configured else None

    async def execute_batch(self, tool_calls: list) -> list[ToolCallResult]:
        """Execute multiple tool calls."""
        results = []
        for tc in tool_calls:
            result = await self.execute(tc)
            results.append(result)
        return results

    async def execute(self, tool_call: dict) -> ToolCallResult:
        """Execute a single tool call."""
        tool_call_id = tool_call.get("id", "unknown")
        function = tool_call.get("function", {})
        name = function.get("name", "")
        arguments_str = function.get("arguments", "{}")

        try:
            arguments = json.loads(arguments_str)
        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse arguments: {e}")
            logger.error(f"Raw arguments string (len={len(arguments_str)}): {arguments_str[:500]}")
            return ToolCallResult(
                tool_call_id=tool_call_id,
                name=name,
                result={"error": f"Invalid arguments: {e}"},
                error=str(e),
            )

        try:
            if name == "search_datasets":
                result = await self._search_datasets(arguments.get("query", ""))
            elif name == "get_dataset":
                result = await self._get_dataset(arguments.get("dataset_id", ""))
            elif name == "get_uploaded_datasets":
                result = await self._get_uploaded_datasets()
            elif name == "execute_map_action":
                # Return arguments directly for parsing by AgentLoop
                result = arguments
            elif name == "poi_search":
                result = await self._poi_search(arguments)
            elif name == "geocode":
                result = await self._geocode(arguments)
            elif name == "route_planning":
                result = await self._route_planning(arguments)
            else:
                result = {"error": f"Unknown tool: {name}"}

            return ToolCallResult(
                tool_call_id=tool_call_id,
                name=name,
                result=result,
            )
        except Exception as e:
            logger.error(f"Tool {name} failed: {e}")
            return ToolCallResult(
                tool_call_id=tool_call_id,
                name=name,
                result={"error": str(e)},
                error=str(e),
            )

    async def _search_datasets(self, query: str) -> dict:
        """Search datasets, handling sync/async."""
        if len(query) < 2:
            return {"datasets": [], "count": 0, "message": "查询太短，至少需要 2 个字符"}

        # Call search - may be sync or async
        search_result = self.dataset_repo.search(query)

        # Handle sync/async using asyncio.iscoroutine()
        if asyncio.iscoroutine(search_result):
            datasets = await search_result
        else:
            datasets = search_result

        return {
            "datasets": [
                {
                    "id": ds.id,
                    "name": ds.name,
                    "geometry_type": ds.geometry_type,
                    "description": ds.description,
                    "aliases": list(ds.aliases) if ds.aliases else [],
                }
                for ds in datasets
            ],
            "count": len(datasets),
        }

    async def _get_dataset(self, dataset_id: str) -> dict:
        """Get dataset details, handling sync/async."""
        if not dataset_id:
            return {"error": "dataset_id is required"}

        get_result = self.dataset_repo.get(dataset_id)

        if asyncio.iscoroutine(get_result):
            dataset = await get_result
        else:
            dataset = get_result

        bounds_dict = None
        if dataset.bounds:
            bounds_dict = {
                "west": dataset.bounds.west,
                "south": dataset.bounds.south,
                "east": dataset.bounds.east,
                "north": dataset.bounds.north,
            }

        return {
            "id": dataset.id,
            "name": dataset.name,
            "geometry_type": dataset.geometry_type,
            "description": dataset.description,
            "bounds": bounds_dict,
            "aliases": list(dataset.aliases) if dataset.aliases else [],
        }

    async def _get_uploaded_datasets(self) -> dict:
        """Get all uploaded datasets directly from database."""
        if not self.uploads:
            return {"datasets": [], "count": 0, "message": "UploadRepository 未配置"}

        # 直接从数据库查询所有上传数据
        list_result = self.uploads.list()

        if asyncio.iscoroutine(list_result):
            uploads_list = await list_result
        else:
            uploads_list = list_result

        datasets = [
            {
                "id": ds.dataset_id,
                "name": ds.name,
                "geometry_type": ds.geometry_type,
                "feature_count": ds.feature_count,
            }
            for ds in uploads_list
        ]

        return {
            "datasets": datasets,
            "count": len(datasets),
        }

    async def _poi_search(self, args: dict) -> dict:
        """执行POI搜索"""
        if not self.amap_service:
            return {"error": "高德API未配置，请设置GAODE环境变量"}

        keywords = args.get("keywords") or args.get("query", "")
        limit = args.get("limit") or args.get("offset") or 10
        page = args.get("page") or 1
        try:
            result = await self.amap_service.poi_search(
                keywords=keywords,
                location=args.get("location"),
                city=args.get("city"),
                radius=args.get("radius", 5000),
                offset=limit,
                page=page,
            )

            # 返回格式强制触发poi_search_result action（类似route_planning）
            pois_data = [
                {
                    "id": p.id,
                    "name": p.name,
                    "address": p.address,
                    "location": p.location,
                    "rating": p.rating,
                    "cost": p.cost,
                    "distance": p.distance,
                }
                for p in result.pois
            ]

            # Direct action format - bypass execute_map_action
            return {
                "direct_action": "poi_search_result",
                "query": keywords,
                "location": args.get("location") or args.get("city", ""),
                "pois": pois_data,
                "total_count": result.count,
                "limit": limit,
                "page": page,
            }
        except AmapAPIError as e:
            return {"error": str(e)}
        except Exception as e:
            logger.error(f"POI搜索失败: {e}")
            return {"error": f"POI搜索失败: {e}"}

    async def _geocode(self, args: dict) -> dict:
        """执行地理编码，返回mark_location action"""
        if not self.amap_service:
            return {"error": "高德API未配置，请设置GAODE环境变量"}

        address = args.get("address", "")
        try:
            result = await self.amap_service.geocode(address=address)

            # Direct action format - return mark_location action directly
            return {
                "direct_action": "mark_location",
                "name": address,
                "location": result.location,
                "description": f"{address}，位于{result.city or ''}",
                "coordSystem": "gcj02",  # 高德使用GCJ-02坐标系
                "city": result.city,
                "adcode": result.adcode,
                "level": result.level,
            }
        except AmapAPIError as e:
            # 当查不到地址时，直接返回chat action告知用户
            import time
            timestamp = time.strftime("%H:%M:%S")
            print(f"[{timestamp}] GEOCODE: AmapAPIError for '{address}': {e}")
            return {
                "direct_action": "chat",
                "response": f'抱歉，我在高德地图上找不到"{address}"的精确位置。请尝试提供更准确的地址名称，例如使用完整官方名称。',
                "reason": f"geocode API返回: {e}",
            }
        except Exception as e:
            import time
            timestamp = time.strftime("%H:%M:%S")
            print(f"[{timestamp}] GEOCODE: Exception for '{address}': {e}")
            logger.error(f"地理编码失败: {e}")
            return {"error": f"地理编码失败: {e}"}

    async def _route_planning(self, args: dict) -> dict:
        """执行路径规划"""
        if not self.amap_service:
            return {"error": "高德API未配置，请设置GAODE环境变量"}

        mode = args.get("mode", "driving")
        try:
            result = await self.amap_service.route_planning(
                origin=args.get("origin", ""),
                destination=args.get("destination", ""),
                mode=mode,
                city=args.get("city"),  # 公交导航需要城市参数
            )

            # Store full polyline data in cache, return only route_id
            full_data = {
                "origin": result.origin,
                "destination": result.destination,
                "polyline": result.polyline,
                "distance": result.distance,
                "duration": result.duration,
                "steps": [
                    {
                        "instruction": s.instruction,
                        "road": s.road,
                        "distance": s.distance,
                        "duration": s.duration,
                        "polyline": s.polyline,
                    }
                    for s in result.steps
                ],
            }
            route_id = store_route(full_data)

            # Return minimal info for LLM + route_id for frontend
            # Include origin/destination names from args
            origin_name = args.get("origin_name", "")
            destination_name = args.get("destination_name", "")
            return {
                "direct_action": "route_layer",
                "route_id": route_id,
                "origin": {
                    "name": origin_name or result.origin,
                    "location": result.origin,
                },
                "destination": {
                    "name": destination_name or result.destination,
                    "location": result.destination,
                },
                "distance": result.distance,
                "duration": result.duration,
                "mode": args.get("mode", "driving"),
            }
        except AmapAPIError as e:
            # 公交导航权限不足时给用户友好提示
            if e.code == "10012" and mode == "transit":
                return {
                    "error": "公交导航功能暂不可用（API权限不足）。请直接回复用户，告诉用户公交导航不可用，询问是否需要步行或驾车路线。不要再调用其他路线规划工具。",
                    "transit_unavailable": True,
                    "do_not_fallback": True,
                }
            return {"error": str(e)}
        except Exception as e:
            logger.error(f"路径规划失败: {e}")
            return {"error": f"路径规划失败: {e}"}
