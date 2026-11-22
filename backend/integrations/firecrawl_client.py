"""
Firecrawl scrape fallback (Stage 1).

Uses the REST API via httpx so we do not require the Firecrawl SDK.
Set FIRECRAWL_API_KEY to enable.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

import httpx

from config import FIRECRAWL_API_KEY, FIRECRAWL_BASE_URL, USE_FIRECRAWL

logger = logging.getLogger(__name__)


async def firecrawl_scrape(url: str, timeout: float = 60.0) -> Dict[str, Any]:
    """
    Scrape a URL via Firecrawl. Returns {ok, text, error, http_status, raw}.
    """
    if not USE_FIRECRAWL:
        return {
            "ok": False,
            "text": "",
            "error": "FIRECRAWL_API_KEY not set",
            "http_status": None,
            "error_class": "disabled",
        }

    headers = {
        "Authorization": f"Bearer {FIRECRAWL_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "url": url,
        "formats": ["markdown", "html"],
        "onlyMainContent": True,
    }
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                f"{FIRECRAWL_BASE_URL.rstrip('/')}/scrape",
                headers=headers,
                json=payload,
            )
            status = resp.status_code
            if status >= 400:
                logger.warning(f"Firecrawl HTTP {status} for {url}: {resp.text[:200]}")
                return {
                    "ok": False,
                    "text": "",
                    "error": f"Firecrawl HTTP {status}",
                    "http_status": status,
                    "error_class": "403" if status == 403 else "failed",
                }
            data = resp.json()
            inner = data.get("data") or data
            text = (
                inner.get("markdown")
                or inner.get("content")
                or ""
            )
            if not text and isinstance(inner.get("html"), str):
                # last resort: strip tags lightly via length check only
                text = inner["html"]
            text = (text or "").strip()
            if len(text) < 50:
                return {
                    "ok": False,
                    "text": text,
                    "error": "Firecrawl returned empty/short content",
                    "http_status": status,
                    "error_class": "empty",
                }
            return {
                "ok": True,
                "text": text,
                "error": None,
                "http_status": status,
                "error_class": None,
                "metadata": inner.get("metadata") or {},
            }
    except httpx.TimeoutException:
        logger.warning(f"Firecrawl timeout for {url}")
        return {
            "ok": False,
            "text": "",
            "error": "Firecrawl timeout",
            "http_status": None,
            "error_class": "timeout",
        }
    except Exception as e:
        logger.warning(f"Firecrawl failed for {url}: {e}")
        return {
            "ok": False,
            "text": "",
            "error": str(e)[:300],
            "http_status": None,
            "error_class": "failed",
        }
