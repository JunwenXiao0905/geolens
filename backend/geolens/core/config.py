from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class RuntimeSettings(BaseSettings):
    deepseek_api_key: str | None = None
    deepseek_base_url: str = "https://api.deepseek.com/v1"
    deepseek_model: str = "deepseek-v4-flash"  # DeepSeek V4; deepseek-chat retires 2026-07-24
    langfuse_enabled: bool = False
    langfuse_host: str = "http://localhost:3000"
    ai_webgis_frontend_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    ai_webgis_upload_max_bytes: int = 2_000_000
    ai_webgis_upload_max_features: int = 5_000
    ai_webgis_upload_dirname: str = "uploads"
    ai_webgis_upload_url_prefix: str = "/data/ai-webgis-agent/uploads"
    ai_webgis_max_agent_steps: int = 30
    ai_webgis_max_llm_calls: int = 20
    ai_webgis_max_tool_calls: int = 30
    ai_webgis_max_map_actions: int = 12
    ai_webgis_max_reviewer_failures: int = 3
    ai_webgis_max_needs_user_loops: int = 3
    ai_webgis_llm_timeout_seconds: float = 45
    ai_webgis_tool_timeout_seconds: float = 30
    ai_webgis_coder_timeout_seconds: float = 60
    ai_webgis_coder_use_docker: bool = True
    ai_webgis_coder_image: str = "geolens-coder:cpu"
    ai_webgis_executor_timeout_seconds: float = 30

    # PostgreSQL / PostGIS
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_user: str = "postgres"
    postgres_password: str | None = None
    postgres_database: str = "ai_webgis"

    # 高德地图API
    gaode_api_key: str | None = Field(default=None, alias="GAODE", description="高德Web服务API Key")

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def model_configured(self) -> bool:
        return bool(self.deepseek_api_key and self.deepseek_api_key.strip())

    @property
    def amap_configured(self) -> bool:
        """检查高德API是否配置"""
        return bool(self.gaode_api_key and self.gaode_api_key.strip())

    @property
    def cors_origins(self) -> list[str]:
        return [
            origin.strip()
            for origin in self.ai_webgis_frontend_origins.split(",")
            if origin.strip()
        ]


@lru_cache
def get_settings() -> RuntimeSettings:
    return RuntimeSettings()
