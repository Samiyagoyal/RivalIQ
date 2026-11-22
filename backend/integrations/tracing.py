"""
Langfuse observability helpers.

When LANGFUSE_PUBLIC_KEY + LANGFUSE_SECRET_KEY are set, spans are sent to Langfuse.
Otherwise helpers are no-ops so local/demo runs stay quiet.
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Any, Dict, Iterator, Optional

from config import (
    LANGFUSE_PUBLIC_KEY,
    LANGFUSE_SECRET_KEY,
    LANGFUSE_HOST,
    USE_LANGFUSE,
)

logger = logging.getLogger(__name__)

_langfuse = None
_init_attempted = False


def get_langfuse():
    """Lazy-init Langfuse client (or None)."""
    global _langfuse, _init_attempted
    if _init_attempted:
        return _langfuse
    _init_attempted = True
    if not USE_LANGFUSE:
        logger.info("Langfuse not configured — tracing disabled")
        return None
    try:
        from langfuse import Langfuse
        _langfuse = Langfuse(
            public_key=LANGFUSE_PUBLIC_KEY,
            secret_key=LANGFUSE_SECRET_KEY,
            host=LANGFUSE_HOST,
        )
        logger.info(f"Langfuse tracing ACTIVE (host={LANGFUSE_HOST})")
    except Exception as e:
        logger.warning(f"Langfuse init failed ({e}) — tracing disabled")
        _langfuse = None
    return _langfuse


@contextmanager
def observe_span(
    name: str,
    *,
    input: Any = None,
    metadata: Optional[Dict[str, Any]] = None,
    as_type: str = "span",
) -> Iterator[Any]:
    """
    Context manager that creates a Langfuse span/generation when configured.
    Yields a span-like object with .update(output=..., metadata=...) or a no-op stub.
    """
    client = get_langfuse()
    if client is None:
        yield _NoOpSpan()
        return

    span = None
    try:
        # Prefer start_as_current_observation (Langfuse v3+) when available
        start = getattr(client, "start_as_current_observation", None)
        if callable(start):
            with start(name=name, as_type=as_type, input=input, metadata=metadata or {}) as span:
                yield span
            return
        # Fallback: start_span API
        start_span = getattr(client, "start_span", None)
        if callable(start_span):
            span = start_span(name=name, input=input, metadata=metadata or {})
            yield span
            end = getattr(span, "end", None)
            if callable(end):
                end()
            return
        yield _NoOpSpan()
    except Exception as e:
        logger.debug(f"Langfuse span '{name}' error: {e}")
        yield _NoOpSpan()
    finally:
        try:
            flush = getattr(client, "flush", None)
            if callable(flush):
                flush()
        except Exception:
            pass


def trace_llm_call(
    *,
    name: str,
    prompt: str,
    response: str,
    model: str,
    metadata: Optional[Dict[str, Any]] = None,
) -> None:
    """Record a single LLM generation in Langfuse (best-effort)."""
    client = get_langfuse()
    if client is None:
        return
    try:
        with observe_span(
            name,
            input=prompt[:4000],
            metadata={"model": model, **(metadata or {})},
            as_type="generation",
        ) as span:
            update = getattr(span, "update", None)
            if callable(update):
                update(output=response[:4000])
    except Exception as e:
        logger.debug(f"trace_llm_call failed: {e}")


class _NoOpSpan:
    def update(self, **kwargs: Any) -> None:
        return None

    def end(self, **kwargs: Any) -> None:
        return None
