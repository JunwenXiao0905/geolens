"""Shared domain capabilities invoked by agents / graph / HTTP during execution.

Distinct from ``modules/`` (HTTP entry points) and ``lib/`` (pure utilities):
these are stateful / side-effecting domain modules called from multiple layers
(agents + the LangGraph service), not HTTP routes themselves.
"""
