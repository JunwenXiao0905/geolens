"""
DEPRECATED: This router is deprecated.

Use LangGraph Platform API instead:
- POST /threads/{thread_id}/runs for run creation
- GET /threads/{thread_id}/runs/{run_id}/stream for SSE streaming

This module has been disabled as the legacy workflow service (service.py) has been
removed. The old run_workflow/build_workflow functions are no longer available.

Migration guide:
- Use `langgraph dev` to start the API server locally
- Frontend should use @langchain/langgraph-sdk Client class
- Thread management: client.threads.create(), client.threads.get()
- Run management: client.runs.create(), client.runs.stream()
"""

# This module is intentionally empty.
# The /runs endpoints have been removed along with the legacy workflow service.
# See ARCHITECTURE.md for migration details.
