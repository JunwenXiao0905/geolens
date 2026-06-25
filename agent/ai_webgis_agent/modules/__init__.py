"""FastAPI business modules."""

__all__ = [
    "session_router",
    "upload_router",
    "dataset_router",
    "system_router",
    "langgraph_router",
]


def __getattr__(name: str):
    if name == "session_router":
        from .session.router import router

        return router
    if name == "upload_router":
        from .upload.router import router

        return router
    if name == "dataset_router":
        from .dataset.router import router

        return router
    if name == "system_router":
        from .system.router import router

        return router
    if name == "langgraph_router":
        from .langgraph_api import langgraph_router

        return langgraph_router
    raise AttributeError(name)
