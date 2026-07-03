"""LLM model creation for different agents."""

from langchain_openai import ChatOpenAI

from geolens.core import RuntimeSettings, get_settings


def create_llm(agent_name: str, settings: RuntimeSettings | None = None) -> ChatOpenAI:
    """Create LLM instance for specific agent.

    Model comes from ``settings.deepseek_model`` (``DEEPSEEK_MODEL`` env, default
    ``deepseek-v4-flash``); a per-agent override can be set in ``agent_configs``
    below — e.g. pin Coder to ``deepseek-v4-pro``. ``base_url`` points at the
    DeepSeek OpenAI-compatible endpoint.

    Args:
        agent_name: Agent name (planner, manager, amap, coder, executor, reviewer)
        settings: Runtime settings (optional, defaults to global settings)

    Returns:
        ChatOpenAI instance configured for DeepSeek API
    """
    if settings is None:
        settings = get_settings()

    base_url = settings.deepseek_base_url or "https://api.deepseek.com/v1"
    api_key = settings.deepseek_api_key
    if not api_key:
        raise ValueError("DEEPSEEK_API_KEY not configured")

    default_model = settings.deepseek_model or "deepseek-v4-flash"

    # Per-agent tuning. Omit "model" to use the shared default; set it to pin an
    # agent to a specific tier (e.g. "coder": {"model": "deepseek-v4-pro", ...}).
    agent_configs = {
        "planner": {"temperature": 0.3},
        "manager": {"temperature": 0.1},   # Low temp for routing
        "amap": {"temperature": 0.3},
        "coder": {"temperature": 0.2},     # Low temp for code
        "executor": {"temperature": 0.3},
        "reviewer": {"temperature": 0.1},  # Low temp for review
    }

    config = {"temperature": 0.3, **agent_configs.get(agent_name, {})}
    model = config.get("model", default_model)

    return ChatOpenAI(
        model=model,
        model_name=model,  # explicit → Langfuse model-name parsing is reliable
        temperature=config["temperature"],
        openai_api_key=api_key,
        openai_api_base=base_url,
        timeout=settings.ai_webgis_llm_timeout_seconds,
    )
