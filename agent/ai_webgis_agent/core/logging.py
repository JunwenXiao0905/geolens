"""Centralized logging configuration for the AI WebGIS Agent runtime.

Design goals (borrowed from GeoAgent's logger.py, rebuilt on the stdlib):
- One `dictConfig` setup so every `logging.getLogger(__name__)` in the codebase
  actually emits (previously they had no handlers and were silently dropped).
- Correlation ContextVars injected into every record, so multi-agent graph logs
  can be traced to a thread, run, task, and tool call.
- Colored console output (TTY only) + rotating file handler under ``logs/``.
- Plays nicely with uvicorn: we re-attach our handlers to uvicorn's loggers.
"""

from __future__ import annotations

import logging
import logging.config
import os
import sys
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from ai_webgis_agent.core.observability import sanitize_diagnostics

# ContextVars holding the current correlation ids. Set these at request/stream
# and graph-node boundaries so downstream logs carry them.
_thread_id_var: ContextVar[str] = ContextVar("thread_id", default="-")
_run_id_var: ContextVar[str] = ContextVar("run_id", default="-")
_task_id_var: ContextVar[str] = ContextVar("task_id", default="-")
_tool_call_id_var: ContextVar[str] = ContextVar("tool_call_id", default="-")

_CONFIGURED = False


def set_thread_id(thread_id: str | None) -> None:
    """Bind a thread_id to the current context (and any code it calls)."""
    _thread_id_var.set(thread_id or "-")


def set_run_id(run_id: str | None) -> None:
    """Bind a run_id to the current context."""
    _run_id_var.set(run_id or "-")


def set_task_id(task_id: str | None) -> None:
    """Bind a task_id to the current context."""
    _task_id_var.set(task_id or "-")


def set_tool_call_id(tool_call_id: str | None) -> None:
    """Bind a tool_call_id to the current context."""
    _tool_call_id_var.set(tool_call_id or "-")


def set_correlation_ids(
    *,
    thread_id: str | None = None,
    run_id: str | None = None,
    task_id: str | None = None,
    tool_call_id: str | None = None,
) -> None:
    """Bind all available correlation ids to the current context."""
    set_thread_id(thread_id)
    set_run_id(run_id)
    set_task_id(task_id)
    set_tool_call_id(tool_call_id)


def get_thread_id() -> str:
    return _thread_id_var.get()


def get_run_id() -> str:
    return _run_id_var.get()


def get_task_id() -> str:
    return _task_id_var.get()


def get_tool_call_id() -> str:
    return _tool_call_id_var.get()


class CorrelationIdFilter(logging.Filter):
    """Inject current correlation ContextVars into every LogRecord."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.thread_id = _thread_id_var.get()
        record.run_id = _run_id_var.get()
        record.task_id = _task_id_var.get()
        record.tool_call_id = _tool_call_id_var.get()
        return True


class ColorFormatter(logging.Formatter):
    """ANSI-colored formatter; colors the level name on TTYs only."""

    _COLORS = {
        logging.DEBUG: "\033[36m",     # cyan
        logging.INFO: "\033[32m",      # green
        logging.WARNING: "\033[33m",   # yellow
        logging.ERROR: "\033[31m",     # red
        logging.CRITICAL: "\033[1;31m",  # bold red
    }
    _RESET = "\033[0m"

    def __init__(self, fmt: str, datefmt: str | None = None, *, use_color: bool = True):
        super().__init__(fmt, datefmt)
        self.use_color = use_color

    def format(self, record: logging.LogRecord) -> str:
        original_msg = record.msg
        original_args = record.args
        original_exc_text = record.exc_text
        original_levelname = record.levelname
        try:
            record.args = _sanitize_log_args(record.args)
            if not record.args:
                record.msg = sanitize_diagnostics(record.msg)
            record.exc_text = None
            if self.use_color:
                color = self._COLORS.get(record.levelno, "")
                record.levelname = f"{color}{record.levelname}{self._RESET}"
            return sanitize_diagnostics(super().format(record))
        finally:
            record.msg = original_msg
            record.args = original_args
            record.exc_text = original_exc_text
            record.levelname = original_levelname

    def formatException(self, ei) -> str:
        return "[redacted-stack]"


def _sanitize_log_args(args: Any) -> Any:
    if isinstance(args, tuple):
        return tuple(sanitize_diagnostics(item) for item in args)
    if isinstance(args, dict):
        return {key: sanitize_diagnostics(value) for key, value in args.items()}
    return sanitize_diagnostics(args)


def setup_logging(level: str | None = None) -> None:
    """Configure root + uvicorn loggers. Idempotent across calls.

    Call once at import time and again in the FastAPI lifespan startup, so our
    config wins even if uvicorn re-initialises logging after importing the app.
    """
    global _CONFIGURED

    log_level = (level or os.getenv("AI_WEBGIS_LOG_LEVEL", "INFO")).upper()
    log_dir = Path(os.getenv("AI_WEBGIS_LOG_DIR", "logs"))
    log_dir.mkdir(parents=True, exist_ok=True)
    use_color = sys.stderr.isatty()

    fmt = (
        "%(asctime)s | %(levelname)-8s | thread=%(thread_id)s | run=%(run_id)s | "
        "task=%(task_id)s | tool=%(tool_call_id)s | %(name)s | %(message)s"
    )
    datefmt = "%H:%M:%S"

    logging.config.dictConfig({
        "version": 1,
        "disable_existing_loggers": False,
        "filters": {
            "correlation": {"()": "ai_webgis_agent.core.logging.CorrelationIdFilter"},
        },
        "formatters": {
            "color": {
                "()": "ai_webgis_agent.core.logging.ColorFormatter",
                "fmt": fmt,
                "datefmt": datefmt,
                "use_color": use_color,
            },
            "plain": {
                "()": "ai_webgis_agent.core.logging.ColorFormatter",
                "fmt": "%(asctime)s | %(levelname)-8s | thread=%(thread_id)s | run=%(run_id)s | task=%(task_id)s | tool=%(tool_call_id)s | %(name)s | %(message)s",
                "datefmt": "%Y-%m-%d %H:%M:%S",
                "use_color": False,
            },
        },
        "handlers": {
            "console": {
                "class": "logging.StreamHandler",
                "stream": "ext://sys.stderr",
                "formatter": "color",
                "filters": ["correlation"],
                "level": log_level,
            },
            "file": {
                "class": "logging.handlers.RotatingFileHandler",
                "filename": str(log_dir / "agent.log"),
                "maxBytes": 5_000_000,
                "backupCount": 3,
                "encoding": "utf-8",
                "formatter": "plain",
                "filters": ["correlation"],
                "level": log_level,
            },
        },
        "root": {"handlers": ["console", "file"], "level": log_level},
        "loggers": {
            # Our package
            "ai_webgis_agent": {"level": log_level, "propagate": True},
            # uvicorn: re-route through our handlers (avoid duplicate handlers)
            "uvicorn": {"handlers": ["console", "file"], "level": "INFO", "propagate": False},
            "uvicorn.error": {"handlers": ["console", "file"], "level": "INFO", "propagate": False},
            "uvicorn.access": {"handlers": ["console", "file"], "level": "INFO", "propagate": False},
            # Quiet noisy third parties
            "httpx": {"level": "WARNING", "propagate": True},
            "httpcore": {"level": "WARNING", "propagate": True},
            "langchain_openai": {"level": "WARNING", "propagate": True},
            "openai": {"level": "WARNING", "propagate": True},
        },
    })

    _CONFIGURED = True
    logging.getLogger("ai_webgis_agent").debug(
        "logging configured: level=%s color=%s dir=%s", log_level, use_color, log_dir
    )


def get_logger(name: str) -> logging.Logger:
    """Convenience accessor used by modules that want an explicit name."""
    return logging.getLogger(name)
