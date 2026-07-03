"""Langfuse + LangGraph + DeepSeek smoke test for GeoLens (Step 0 gate).

Verifies the two highest-risk integration points BEFORE wiring the real app:

  (1) async root-span visibility  -- Langfuse issue #13023: LangchainCallbackHandler
      root trace only appears at process exit in async / FastAPI / astream.
      Workaround under test: start_as_current_observation + langfuse.flush().
  (2) DeepSeek token capture      -- Langfuse issues #8025 / #8293: ChatOpenAI with
      a custom base_url may emit a SPAN instead of a GENERATION, losing usage/cost.
      Fallback under test: read AIMessage.usage_metadata manually.

This is the go/no-go gate for docs/reliability.md Step 0.

---------------------------------------------------------------------------
SETUP
---------------------------------------------------------------------------
1. Start self-hosted Langfuse (project stack at repo root):

     # fill the "Langfuse" section in .env first (see .env.example)
     docker compose -f docker-compose.langfuse.yml up -d
     # UI: http://localhost:3000 — log in with LANGFUSE_INIT_USER_EMAIL/_PASSWORD from .env.
     # The project + API keys are auto-bootstrapped from LANGFUSE_INIT_* (no UI onboarding).

2. Export env (or read from .env). Keys come from the "Langfuse" section of .env:

     export DEEPSEEK_API_KEY=...
     export LANGFUSE_HOST=http://localhost:3000
     export LANGFUSE_PUBLIC_KEY=pk-lf-...   # == LANGFUSE_INIT_PROJECT_PUBLIC_KEY in .env
     export LANGFUSE_SECRET_KEY=sk-lf-...   # == LANGFUSE_INIT_PROJECT_SECRET_KEY in .env

3. Install (into the backend venv):

     pip install langfuse langchain langgraph langchain-openai

---------------------------------------------------------------------------
RUN
---------------------------------------------------------------------------
     python backend/scripts/smoke_langfuse.py

---------------------------------------------------------------------------
READ THE RESULT (the script pauses so you can check the UI)
---------------------------------------------------------------------------
- It prints a trace URL. Open it IMMEDIATELY (before pressing Enter to exit).
  * trace visible NOW (before exit)        -> #13023 workaround OK (async usable)
  * trace only appears after process exit  -> #13023 still bites -> Plan B (Phoenix/OTel)
- On the trace, find the DeepSeek LLM observation:
  * type = GENERATION with input/output tokens -> DeepSeek usage auto-captured (cost OK)
  * type = SPAN, no tokens                     -> #8025 hit; rely on manual fallback
- The script also prints `usage_metadata` from the AIMessage: if it is populated,
  the manual fallback (span.update(usage=...)) is viable even if #8025 hits.
"""
from __future__ import annotations

import asyncio
import os
import sys
from typing import Any

# --- fail fast on missing env ------------------------------------------------
for required in ("DEEPSEEK_API_KEY", "LANGFUSE_HOST", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
    if not os.environ.get(required):
        sys.exit(f"[smoke] missing env: {required}. See module docstring for SETUP.")

from langchain_openai import ChatOpenAI  # noqa: E402
from langfuse import get_client, propagate_attributes  # noqa: E402
from langfuse.langchain import CallbackHandler  # noqa: E402
from langgraph.graph import START, END, StateGraph  # noqa: E402
from typing_extensions import TypedDict  # noqa: E402

DEEPSEEK_BASE = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")
LANGFUSE_URL = os.environ.get("LANGFUSE_HOST", "http://localhost:3000")


class State(TypedDict):
    topic: str
    answer: str
    usage: Any


def make_llm() -> ChatOpenAI:
    # model_name is explicit on purpose: Langfuse model-name parsing can fail for
    # non-native endpoints without it.
    model = os.environ.get("DEEPSEEK_MODEL", "deepseek-v4-flash")
    return ChatOpenAI(
        model=model,
        model_name=model,
        temperature=0.2,
        openai_api_key=os.environ["DEEPSEEK_API_KEY"],
        openai_api_base=DEEPSEEK_BASE,
        timeout=30,
    )


async def llm_node(state: State) -> dict:
    msg = await make_llm().ainvoke(f"用一句话介绍：{state['topic']}")
    usage = getattr(msg, "usage_metadata", None)  # DeepSeek returns OpenAI-style usage
    print(f"[llm_node] usage_metadata = {usage}")
    return {"answer": msg.content, "usage": usage}


async def tool_node(state: State) -> dict:
    # Any fn under the callback becomes a tool span.
    print(f"[tool_node] answer preview: {state['answer'][:60]}...")
    return {}


def build_graph():
    g = StateGraph(State)
    g.add_node("llm", llm_node)
    g.add_node("tool", tool_node)
    g.add_edge(START, "llm")
    g.add_edge("llm", "tool")
    g.add_edge("tool", END)
    return g.compile()


async def main() -> None:
    lf = get_client()
    handler = CallbackHandler()  # NEW per request (issue #3491)

    config = {
        "callbacks": [handler],
        "metadata": {"langfuse_session_id": "smoke", "langfuse_tags": ["smoke", "langgraph"]},
    }

    # Workaround for #13023: explicit root observation in the current async context
    # + propagate_attributes for trace naming; flush() at the end.
    with lf.start_as_current_observation(as_type="span", name="smoke-run") as root, propagate_attributes(
        trace_name="GeoLens smoke", session_id="smoke", tags=["smoke", "langgraph"]
    ):
        root.update(input={"topic": "GIS"})
        async for _ in build_graph().astream({"topic": "GIS"}, config, stream_mode="values"):
            pass
        root.update(output={"status": "done"})

    lf.flush()

    trace_id = getattr(root, "trace_id", None) or getattr(root, "id", None)
    url = f"{LANGFUSE_URL}/traces/{trace_id}" if trace_id else f"{LANGFUSE_URL}/traces"

    print("\n=== SMOKE TEST RESULT ===")
    print(f"Open this NOW (before pressing Enter): {url}")
    print("  - trace visible immediately?        -> #13023 workaround OK")
    print("  - DeepSeek obs type = GENERATION?   -> #8025 not hit (cost works)")
    print("  - usage_metadata printed above?     -> manual fallback viable")
    try:
        input("\nPress Enter to exit (check the UI first)... ")
    except EOFError:
        pass


if __name__ == "__main__":
    asyncio.run(main())
