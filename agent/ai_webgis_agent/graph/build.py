"""Build main multi-agent graph.

Graph structure:
START → InteractionAgent → Manager → [Router]
                              │
    ┌─────────────────────────┼─────────────────────┐
    │                         │                     │
    ▼                         ▼                     │
AmapAgent                  CoderAgent               │
    │                         │                     │
    ▼                         ▼                     │
Reviewer(Amap)            Reviewer(Coder)           │
    │                         │                     │
┌───┴───┐               ┌───┴───┐                  │
REVISION CONTINUE      REVISION CONTINUE          │
    │       │               │       │              │
    ▼       ▼               ▼       ▼              │
Manager   Manager        Manager   Manager        │
(返工)   (收敛结果)       (返工)   (收敛结果)      │
    │       │               │       │              │
    └───────┴───────────────┴───────┴──────────────┘
                              │
                              ▼ (Manager判断完成)
                          Executor
                              │
                              ▼
                       InteractionAgent
                              │
                              ▼
                             END
"""

from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

import logging

from ai_webgis_agent.graph.state import MainState
from ai_webgis_agent.agents import (
    interaction_node,
    interaction_router,
    manager_node,
    manager_router,
    coder_node,
    executor_node,
    reviewer_amap_node,
    reviewer_coder_node,
)
from ai_webgis_agent.agents.amap import run_amap_agent
from ai_webgis_agent.core import get_settings, set_correlation_ids
from ai_webgis_agent.core.observability import annotate_tool_events, correlation_meta
from ai_webgis_agent.repositories import RunRepository
from ai_webgis_agent.runtime_guardrails import (
    GuardrailFailure,
    ensure_guardrail_context,
    guardrail_failure_update,
    increment_guardrail_counter,
    run_with_timeout,
)

logger = logging.getLogger("ai_webgis_agent.graph")


def build_graph(checkpointer: AsyncSqliteSaver):
    """Build the main multi-agent graph.

    Args:
        checkpointer: AsyncSqliteSaver for persistence

    Returns:
        Compiled StateGraph
    """
    workflow = StateGraph(MainState)

    # === Add Nodes ===

    # 1. InteractionAgent: user-facing ingress for answer-only and executable turns.
    workflow.add_node("InteractionAgent", interaction_node)

    # 2. Manager: Task planning, dispatch, and result convergence.
    workflow.add_node("Manager", manager_node)

    # 3. AmapAgent: Gaode API calls (POI search, geocode, route)
    #    The graph is driven by `astream` (async) with AsyncSqliteSaver, so async
    #    nodes run natively — no asyncio.run() wrappers (which would fail under a
    #    running event loop).
    async def amap_node(state: MainState) -> dict:
        """AmapAgent wrapper for graph."""
        task = state.get("manager_output", {})
        task_id = task.get("task_id")
        tool_call_id = task.get("tool_call_id")
        set_correlation_ids(
            thread_id=state.get("session_id"),
            run_id=state.get("run_id"),
            task_id=task_id,
            tool_call_id=tool_call_id,
        )
        guardrails = ensure_guardrail_context(state.get("guardrails"))
        settings = get_settings()
        try:
            guardrails = increment_guardrail_counter(guardrails, "agent_steps", "max_agent_steps")
            guardrails = increment_guardrail_counter(guardrails, "llm_calls", "max_llm_calls")
            guardrails = increment_guardrail_counter(guardrails, "tool_calls", "max_tool_calls")
        except GuardrailFailure as failure:
            return guardrail_failure_update(guardrails, failure)

        task_description = task.get("task_description", "")
        agent_input = task.get("agent_input", {})

        logger.info("[AmapAgent] start: %s | input=%s", task_description, agent_input)
        try:
            result = await run_with_timeout(
                run_amap_agent(task_description, agent_input),
                settings.ai_webgis_tool_timeout_seconds,
                "AmapAgent",
            )
        except GuardrailFailure as failure:
            return guardrail_failure_update(guardrails, failure)
        meta = correlation_meta(
            thread_id=state.get("session_id"),
            run_id=state.get("run_id"),
            task_id=task_id,
            tool_call_id=tool_call_id,
        )
        if isinstance(result, dict):
            result = {
                **result,
                "meta": meta,
                "tool_events": annotate_tool_events(
                    result.get("tool_events"),
                    thread_id=state.get("session_id"),
                    run_id=state.get("run_id"),
                    task_id=task_id,
                    tool_call_id=tool_call_id,
                ),
            }
        logger.info("[AmapAgent] done: keys=%s", list(result.keys()) if isinstance(result, dict) else type(result))
        return {
            "agent_output": result,
            "last_agent": "AmapAgent",
            "guardrails": guardrails,
        }

    workflow.add_node("AmapAgent", amap_node)

    # 4. CoderAgent: GIS code execution (async)
    async def coder_wrapper(state: MainState) -> dict:
        """CoderAgent wrapper with a whole-agent timeout."""
        task = state.get("manager_output", {})
        set_correlation_ids(
            thread_id=state.get("session_id"),
            run_id=state.get("run_id"),
            task_id=task.get("task_id"),
            tool_call_id=task.get("tool_call_id"),
        )
        settings = get_settings()
        guardrails = ensure_guardrail_context(state.get("guardrails"))
        try:
            return await run_with_timeout(
                coder_node(state),
                settings.ai_webgis_coder_timeout_seconds,
                "CoderAgent",
            )
        except GuardrailFailure as failure:
            return guardrail_failure_update(guardrails, failure)

    workflow.add_node("CoderAgent", coder_wrapper)

    # 5. Reviewers: Check agent results (synchronous)
    workflow.add_node("ReviewerAmap", reviewer_amap_node)
    workflow.add_node("ReviewerCoder", reviewer_coder_node)

    # 6. Executor: Collect results + SSE push (async)
    async def executor_wrapper(state: MainState) -> dict:
        """Executor wrapper that needs RunRepository."""
        from ai_webgis_agent.dependencies import get_run_repository

        store = get_run_repository()
        task = state.get("manager_output", {})
        set_correlation_ids(
            thread_id=state.get("session_id"),
            run_id=state.get("run_id"),
            task_id=task.get("task_id"),
            tool_call_id=task.get("tool_call_id"),
        )
        logger.info("[Executor] start")
        settings = get_settings()
        guardrails = ensure_guardrail_context(state.get("guardrails"))
        try:
            result = await run_with_timeout(
                executor_node(state, store),
                settings.ai_webgis_executor_timeout_seconds,
                "Executor",
            )
        except GuardrailFailure as failure:
            return guardrail_failure_update(guardrails, failure)
        logger.info("[Executor] done")
        return result

    workflow.add_node("Executor", executor_wrapper)

    # === Add Edges ===

    # Entry point → InteractionAgent
    workflow.add_edge(START, "InteractionAgent")

    # InteractionAgent → END for answer-only/final turns, otherwise Manager.
    def _log_interaction_route(state: MainState) -> str:
        target = interaction_router(state)
        logger.info("[router] InteractionAgent → %s", target)
        return target

    workflow.add_conditional_edges(
        "InteractionAgent",
        _log_interaction_route,
        {
            "Manager": "Manager",
            "END": END,
        },
    )

    # Manager → Router (conditional)
    workflow.add_conditional_edges(
        "Manager",
        manager_router,
        {
            "AmapAgent": "AmapAgent",
            "CoderAgent": "CoderAgent",
            "Executor": "Executor",
            "InteractionAgent": "InteractionAgent",
        },
    )

    # AmapAgent → ReviewerAmap
    workflow.add_edge("AmapAgent", "ReviewerAmap")

    # CoderAgent → ReviewerCoder
    workflow.add_edge("CoderAgent", "ReviewerCoder")

    # Reviewer routers
    def review_router(state: MainState) -> str:
        """Route based on review_result."""
        return state.get("review_result", "CONTINUE")

    workflow.add_conditional_edges(
        "ReviewerAmap",
        review_router,
        {
            "CONTINUE": "Manager",
            "REVISION": "Manager",
        },
    )

    workflow.add_conditional_edges(
        "ReviewerCoder",
        review_router,
        {
            "CONTINUE": "Manager",
            "REVISION": "Manager",
        },
    )

    # Executor adapts structured output into map actions; InteractionAgent owns
    # final user-facing wording.
    workflow.add_edge("Executor", "InteractionAgent")

    # Compile with checkpointer
    return workflow.compile(checkpointer=checkpointer)


def build_simple_graph():
    """Build simple graph without checkpointer (for testing).

    Returns:
        Compiled StateGraph with MemorySaver
    """
    from langgraph.checkpoint.memory import MemorySaver

    return build_graph(MemorySaver())


# Singleton graph instance
_graph_instance = None


def get_graph():
    """Get or create the graph instance.

    Returns:
        Compiled StateGraph with SqliteSaver
    """
    global _graph_instance

    if _graph_instance is None:
        from ai_webgis_agent.dependencies import get_checkpointer

        checkpointer = get_checkpointer()
        _graph_instance = build_graph(checkpointer)

    return _graph_instance
