"""Router functions for graph conditional edges."""

from typing import Literal

from ai_webgis_agent.graph.state import MainState


def manager_router(state: MainState) -> Literal["AmapAgent", "CoderAgent", "Executor"]:
    """Route from Manager to next agent.

    Args:
        state: Current graph state

    Returns:
        Next node name
    """
    manager_output = state.get("manager_output")

    if not manager_output:
        return "Executor"

    next_agent = manager_output.get("next_agent")

    if next_agent == "Executor":
        return "Executor"

    return next_agent


def review_router(state: MainState) -> Literal["CONTINUE", "REVISION"]:
    """Route from Reviewer based on result.

    Args:
        state: Current graph state

    Returns:
        Review result - CONTINUE or REVISION
    """
    return state.get("review_result", "CONTINUE")


def planner_router(state: MainState) -> Literal["Manager", "Planner"]:
    """Route from Planner - if not confirmed, loop back.

    Args:
        state: Current graph state

    Returns:
        Next node - Manager if confirmed, Planner if needs revision
    """
    plan_confirmed = state.get("plan_confirmed", False)

    if plan_confirmed:
        return "Manager"

    return "Planner"