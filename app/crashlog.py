from __future__ import annotations

import logging
import sys
import threading
import traceback
from pathlib import Path
from typing import Any, Optional

_BASE_DIR = Path(__file__).resolve().parent.parent
_LOGS_DIR = _BASE_DIR / "logs"
_CRASH_LOG = _LOGS_DIR / "crash.log"

_logger = logging.getLogger("kylo.crash")
_configured = False


def _ensure_logger() -> logging.Logger:
    global _configured
    if _configured and _logger.handlers:
        return _logger

    _LOGS_DIR.mkdir(parents=True, exist_ok=True)

    _logger.setLevel(logging.DEBUG)
    fh = logging.FileHandler(_CRASH_LOG, encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    _logger.handlers.clear()
    _logger.addHandler(fh)
    _logger.propagate = False
    _configured = True
    return _logger


def log_crash(context: str, exc: Optional[BaseException] = None, extra: str = "") -> None:
    try:
        logger = _ensure_logger()
        if exc is not None:
            text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        else:
            text = traceback.format_exc()
        if extra:
            logger.error("%s | %s\n%s", context, extra, text)
        else:
            logger.error("%s\n%s", context, text)
    except Exception:
        pass


def install_global_hooks() -> None:
    def _sys_hook(exc_type, exc, tb):
        try:
            _ensure_logger().error(
                "Unhandled exception:\n%s",
                "".join(traceback.format_exception(exc_type, exc, tb)),
            )
        except Exception:
            pass
        finally:
            sys.__excepthook__(exc_type, exc, tb)

    def _thread_hook(args: Any):
        try:
            _ensure_logger().error(
                "Unhandled thread exception (%s):\n%s",
                getattr(args.thread, "name", "?"),
                "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)),
            )
        except Exception:
            pass

    sys.excepthook = _sys_hook
    threading.excepthook = _thread_hook