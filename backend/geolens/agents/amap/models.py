"""高德API数据模型"""

from pydantic import BaseModel, Field
from typing import Literal, Any


class POIItem(BaseModel):
    """POI搜索结果单项"""
    id: str = Field(description="POI唯一ID")
    name: str = Field(description="店铺名称")
    address: str = Field(description="地址")
    location: str = Field(description="经纬度坐标，格式: lng,lat")
    type: str = Field(description="类型分类")
    tel: str | None = Field(default=None, description="电话")
    rating: float | None = Field(default=None, description="评分")
    cost: float | None = Field(default=None, description="人均消费")
    distance: int | None = Field(default=None, description="距离(米)")
    photo_url: str | None = Field(default=None, description="首张照片URL")
    cityname: str | None = Field(default=None, description="城市名称")
    adname: str | None = Field(default=None, description="行政区名称")


class POISearchResult(BaseModel):
    """POI搜索结果"""
    count: int = Field(description="总结果数")
    pois: list[POIItem] = Field(description="POI列表")


class GeocodeResult(BaseModel):
    """地理编码结果"""
    location: str = Field(description="坐标点，格式: lng,lat")
    city: str = Field(description="城市名称")
    adcode: str | None = Field(default=None, description="行政区编码")
    level: str | None = Field(default=None, description="匹配级别")


class RouteStep(BaseModel):
    """导航步骤"""
    instruction: str = Field(description="导航指令")
    road: str | None = Field(default=None, description="道路名称")
    distance: int = Field(description="步骤距离(米)")
    duration: int = Field(description="步骤时间(秒)")
    polyline: str | None = Field(default=None, description="步骤坐标串")


class RouteResult(BaseModel):
    """路径规划结果"""
    origin: str = Field(description="起点坐标")
    destination: str = Field(description="终点坐标")
    distance: int = Field(description="总距离(米)")
    duration: int = Field(description="总时间(秒)")
    steps: list[RouteStep] = Field(description="导航步骤")
    polyline: str = Field(description="完整路线坐标串")


class AmapAPIError(Exception):
    """高德API错误"""
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(f"高德API错误 [{code}]: {message}")