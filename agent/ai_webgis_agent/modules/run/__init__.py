"""Run module: Agent workflow execution.

NOTE: The legacy HTTP router (router.py) has been removed.
Use LangGraph Platform API for run management:
- POST /threads/{thread_id}/runs
- GET /threads/{thread_id}/runs/{run_id}/stream
"""
