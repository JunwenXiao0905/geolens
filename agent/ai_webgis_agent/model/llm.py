"""LLM model creation for different agents."""

from langchain_openai import ChatOpenAI

from ai_webgis_agent.core import RuntimeSettings, get_settings


def create_llm(agent_name: str, settings: RuntimeSettings | None = None) -> ChatOpenAI:
    """Create LLM instance for specific agent.

    Args:
        agent_name: Agent name (planner, manager, amap, coder, executor, reviewer)
        settings: Runtime settings (optional, defaults to global settings)

    Returns:
        ChatOpenAI instance configured for DeepSeek API
    """
    if settings is None:
        settings = get_settings()

    # All agents use DeepSeek via OpenAI-compatible endpoint
    base_url = settings.deepseek_base_url or "https://api.deepseek.com/v1"
    api_key = settings.deepseek_api_key

    if not api_key:
        raise ValueError("DEEPSEEK_API_KEY not configured")

    # Different temperature/settings per agent type
    agent_configs = {
        "planner": {"temperature": 0.3, "model": "deepseek-chat"},
        "manager": {"temperature": 0.1, "model": "deepseek-chat"},  # Low temp for routing
        "amap": {"temperature": 0.3, "model": "deepseek-chat"},
        "coder": {"temperature": 0.2, "model": "deepseek-chat"},  # Low temp for code
        "executor": {"temperature": 0.3, "model": "deepseek-chat"},
        "reviewer": {"temperature": 0.1, "model": "deepseek-chat"},  # Low temp for review
    }

    config = agent_configs.get(agent_name, {"temperature": 0.3, "model": "deepseek-chat"})

    return ChatOpenAI(
        model=config["model"],
        temperature=config["temperature"],
        openai_api_key=api_key,
        openai_api_base=base_url,
        timeout=settings.ai_webgis_llm_timeout_seconds,
    )
