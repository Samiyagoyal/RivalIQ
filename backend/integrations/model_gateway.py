"""
Model Gateway – Routes LLM calls through Blaxel, Anthropic, or Gemini.

Priority:
  1. LLM_PROVIDER=gemini (+ GEMINI_API_KEY) → Google Gemini
  2. LLM_PROVIDER=anthropic / blaxel (default) → Blaxel proxy if configured, else Anthropic
  3. If only GEMINI_API_KEY is set → Gemini
  4. Else demo mode (CRUD only)
"""
import logging
from typing import Dict, Any, Optional

import anthropic
from config import (
    ANTHROPIC_API_KEY,
    BLAXEL_API_KEY,
    BLAXEL_WORKSPACE,
    BLAXEL_MODEL_NAME,
    CLAUDE_MODEL,
    GEMINI_API_KEY,
    GEMINI_MODEL,
    LLM_PROVIDER,
    MAX_TOKENS,
    USE_BLAXEL,
    USE_GEMINI,
)

logger = logging.getLogger(__name__)

# ── Blaxel SDK (optional) ──────────────────────────────────
_blaxel_available = False
_bl_model_fn = None
_bl_settings = None

if USE_BLAXEL and not USE_GEMINI:
    try:
        import os
        os.environ["BL_API_KEY"] = BLAXEL_API_KEY
        os.environ["BL_WORKSPACE"] = BLAXEL_WORKSPACE
        from blaxel.core import bl_model as _bl_model_fn_import
        from blaxel.core.common import settings as _bl_settings_import
        _bl_model_fn = _bl_model_fn_import
        _bl_settings = _bl_settings_import
        _blaxel_available = True
        logger.info("Blaxel SDK loaded – routing through Blaxel model gateway")
    except ImportError:
        logger.warning("Blaxel SDK not installed – using direct provider")
    except Exception as e:
        logger.warning(f"Blaxel SDK init failed ({e}) – using direct provider")


def _resolve_mode() -> str:
    """Pick active provider from env/config."""
    provider = (LLM_PROVIDER or "").strip().lower()
    if provider in ("gemini", "google"):
        if GEMINI_API_KEY:
            return "gemini"
        return "demo"
    if provider in ("anthropic", "claude"):
        if USE_BLAXEL and _blaxel_available:
            return "blaxel"
        if ANTHROPIC_API_KEY:
            return "anthropic"
        return "demo"
    # Auto: explicit gemini key without anthropic → gemini
    if USE_GEMINI and not ANTHROPIC_API_KEY:
        return "gemini"
    if USE_BLAXEL and _blaxel_available:
        return "blaxel"
    if ANTHROPIC_API_KEY:
        return "anthropic"
    if USE_GEMINI:
        return "gemini"
    return "demo"


class ModelGateway:
    """Unified LLM client: Gemini | Blaxel | Anthropic."""

    def __init__(self):
        self.mode = _resolve_mode()
        self._blaxel_client: Optional[anthropic.Anthropic] = None
        self._blaxel_model_name: Optional[str] = None
        self._gemini_client = None

        if ANTHROPIC_API_KEY:
            self._anthropic_client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
        else:
            self._anthropic_client = None

        if self.mode == "gemini":
            try:
                from google import genai
                self._gemini_client = genai.Client(api_key=GEMINI_API_KEY)
                logger.info(f"ModelGateway initialized: Gemini → {GEMINI_MODEL}")
            except ImportError:
                self.mode = "demo"
                logger.error(
                    "google-genai not installed. Run: pip install google-genai"
                )
            except Exception as e:
                self.mode = "demo"
                logger.error(f"Gemini init failed ({e})")
        elif self.mode == "anthropic":
            logger.info(f"ModelGateway initialized: Direct Anthropic → {CLAUDE_MODEL}")
        elif self.mode == "blaxel":
            logger.info(f"ModelGateway initialized: Blaxel → {BLAXEL_MODEL_NAME}")
        else:
            logger.warning(
                "No API keys configured — demo mode. "
                "Set ANTHROPIC_API_KEY or GEMINI_API_KEY (and LLM_PROVIDER=gemini) for AI."
            )

    @property
    def active_model(self) -> str:
        if self.mode == "gemini":
            return GEMINI_MODEL
        if self.mode == "blaxel":
            return self._blaxel_model_name or BLAXEL_MODEL_NAME
        if self.mode == "anthropic":
            return CLAUDE_MODEL
        return "none"

    async def _ensure_blaxel_client(self) -> None:
        """Lazily initialize the Blaxel-proxied Anthropic client."""
        if self._blaxel_client is not None:
            return
        bl_model = _bl_model_fn(BLAXEL_MODEL_NAME)
        url, type_, model = await bl_model.get_parameters()
        auth_headers = _bl_settings.auth.get_headers()
        self._blaxel_client = anthropic.Anthropic(
            base_url=url,
            api_key="blaxel-proxy",
            default_headers=auth_headers,
        )
        self._blaxel_model_name = model
        logger.info(f"[BLAXEL] Proxy client ready → {url} (model: {model})")

    async def chat(
        self,
        prompt: str,
        max_tokens: int = MAX_TOKENS,
        system: Optional[str] = None,
    ) -> str:
        """Send a message and return the text response."""
        if self.mode == "demo":
            raise RuntimeError(
                "AI features require ANTHROPIC_API_KEY or GEMINI_API_KEY "
                "(set LLM_PROVIDER=gemini) in .env"
            )
        if self.mode == "gemini":
            return self._chat_gemini(prompt, max_tokens, system)
        if self.mode == "blaxel":
            return await self._chat_blaxel(prompt, max_tokens, system)
        return self._chat_anthropic(prompt, max_tokens, system)

    def _chat_gemini(
        self, prompt: str, max_tokens: int, system: Optional[str]
    ) -> str:
        """Call Google Gemini via google-genai SDK."""
        from google.genai import types

        prompt_preview = prompt[:80].replace("\n", " ")
        logger.info(
            f"[GEMINI] Sending request to '{GEMINI_MODEL}'… (prompt: {prompt_preview}…)"
        )
        config_kwargs: Dict[str, Any] = {"max_output_tokens": max_tokens}
        if system:
            config_kwargs["system_instruction"] = system

        response = self._gemini_client.models.generate_content(
            model=GEMINI_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(**config_kwargs),
        )
        result = (response.text or "").strip()
        if not result:
            # Fallback: stitch text parts if .text is empty
            parts = []
            try:
                for cand in response.candidates or []:
                    content = getattr(cand, "content", None)
                    for part in getattr(content, "parts", None) or []:
                        t = getattr(part, "text", None)
                        if t:
                            parts.append(t)
            except Exception:
                pass
            result = "\n".join(parts).strip()
        logger.info(f"[GEMINI] ✓ Response received ({len(result)} chars)")
        try:
            from integrations.tracing import trace_llm_call
            trace_llm_call(
                name="gemini.chat",
                prompt=prompt,
                response=result,
                model=GEMINI_MODEL,
                metadata={"gateway": "gemini"},
            )
        except Exception:
            pass
        return result

    async def _chat_blaxel(
        self, prompt: str, max_tokens: int, system: Optional[str]
    ) -> str:
        """Call LLM through Blaxel model gateway proxy."""
        prompt_preview = prompt[:80].replace("\n", " ")
        logger.info(
            f"[BLAXEL] Sending request to model '{BLAXEL_MODEL_NAME}' "
            f"via Blaxel gateway… (prompt: {prompt_preview}…)"
        )
        try:
            await self._ensure_blaxel_client()

            messages = [{"role": "user", "content": prompt}]
            kwargs: Dict[str, Any] = {
                "model": self._blaxel_model_name or BLAXEL_MODEL_NAME,
                "max_tokens": max_tokens,
                "messages": messages,
            }
            if system:
                kwargs["system"] = system

            response = self._blaxel_client.messages.create(**kwargs)
            result = response.content[0].text.strip()
            logger.info(f"[BLAXEL] ✓ Response received via Blaxel ({len(result)} chars)")
            return result

        except Exception as e:
            logger.warning(f"[BLAXEL] ✗ Call failed ({e}), falling back to direct Anthropic")
            if self._anthropic_client:
                return self._chat_anthropic(prompt, max_tokens, system)
            raise

    def _chat_anthropic(
        self, prompt: str, max_tokens: int, system: Optional[str]
    ) -> str:
        """Call Anthropic directly."""
        prompt_preview = prompt[:80].replace("\n", " ")
        logger.info(f"[ANTHROPIC] Sending request to '{CLAUDE_MODEL}'… (prompt: {prompt_preview}…)")
        messages = [{"role": "user", "content": prompt}]
        kwargs: Dict[str, Any] = {
            "model": CLAUDE_MODEL,
            "max_tokens": max_tokens,
            "messages": messages,
        }
        if system:
            kwargs["system"] = system

        response = self._anthropic_client.messages.create(**kwargs)
        result = response.content[0].text.strip()
        logger.info(f"[ANTHROPIC] ✓ Response received ({len(result)} chars)")
        try:
            from integrations.tracing import trace_llm_call
            trace_llm_call(
                name="anthropic.chat",
                prompt=prompt,
                response=result,
                model=CLAUDE_MODEL,
                metadata={"gateway": "anthropic"},
            )
        except Exception:
            pass
        return result

    async def chat_with_tools(
        self,
        messages: list,
        tools: list,
        *,
        max_tokens: int = MAX_TOKENS,
        system: Optional[str] = None,
    ) -> Any:
        """
        Native Anthropic tool-use turn. Returns the raw Message object.
        Not supported on Gemini — use scripted pipeline (USE_TOOL_AGENT=0) instead.
        """
        if self.mode == "gemini":
            raise RuntimeError(
                "chat_with_tools is Anthropic-only. "
                "With Gemini, set USE_TOOL_AGENT=0 (scripted Collector→Clusterer→Writer). "
                "Eval capture already does this when RIVALIQ_CAPTURE=1."
            )
        if self.mode == "demo":
            raise RuntimeError(
                "AI features require ANTHROPIC_API_KEY or GEMINI_API_KEY in .env"
            )
        client = self._anthropic_client
        if client is None and self.mode == "blaxel":
            await self._ensure_blaxel_client()
            client = self._blaxel_client
        if client is None:
            raise RuntimeError("No Anthropic client available for tool use")

        model = CLAUDE_MODEL
        if self.mode == "blaxel" and self._blaxel_model_name:
            model = self._blaxel_model_name

        kwargs: Dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": messages,
            "tools": tools,
        }
        if system:
            kwargs["system"] = system

        logger.info(f"[TOOLS] chat_with_tools model={model} tools={[t.get('name') for t in tools]}")
        response = client.messages.create(**kwargs)
        try:
            from integrations.tracing import observe_span
            with observe_span(
                "anthropic.chat_with_tools",
                input={"message_count": len(messages), "tools": [t.get("name") for t in tools]},
                metadata={"model": model, "stop_reason": getattr(response, "stop_reason", None)},
                as_type="generation",
            ) as span:
                update = getattr(span, "update", None)
                if callable(update):
                    update(output={"stop_reason": response.stop_reason, "blocks": len(response.content)})
        except Exception:
            pass
        return response

    @property
    def gateway_mode(self) -> str:
        """Return which gateway is active."""
        return self.mode


# Singleton gateway instance
_gateway: Optional[ModelGateway] = None


def get_model_gateway() -> ModelGateway:
    """Get or create the singleton model gateway."""
    global _gateway
    if _gateway is None:
        _gateway = ModelGateway()
    return _gateway


def reset_model_gateway() -> None:
    """Clear singleton (tests / after env changes)."""
    global _gateway
    _gateway = None
