"""
Model Gateway – Routes LLM calls through Anthropic or Gemini.

Priority:
  1. LLM_PROVIDER=gemini (+ GEMINI_API_KEY) → Google Gemini
  2. LLM_PROVIDER=anthropic → Anthropic Claude
  3. If only GEMINI_API_KEY is set → Gemini
  4. Else if ANTHROPIC_API_KEY → Anthropic
  5. Else demo mode (CRUD only)
"""
import logging
from typing import Dict, Any, Optional

import anthropic
from config import (
    ANTHROPIC_API_KEY,
    CLAUDE_MODEL,
    GEMINI_API_KEY,
    GEMINI_MODEL,
    LLM_PROVIDER,
    MAX_TOKENS,
    USE_GEMINI,
)

logger = logging.getLogger(__name__)


def _resolve_mode() -> str:
    """Pick active provider from env/config."""
    provider = (LLM_PROVIDER or "").strip().lower()
    if provider in ("gemini", "google"):
        if GEMINI_API_KEY:
            return "gemini"
        return "demo"
    if provider in ("anthropic", "claude"):
        if ANTHROPIC_API_KEY:
            return "anthropic"
        return "demo"
    if USE_GEMINI and not ANTHROPIC_API_KEY:
        return "gemini"
    if ANTHROPIC_API_KEY:
        return "anthropic"
    if USE_GEMINI:
        return "gemini"
    return "demo"


class ModelGateway:
    """Unified LLM client: Gemini | Anthropic."""

    def __init__(self):
        self.mode = _resolve_mode()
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
        else:
            logger.warning(
                "No API keys configured — demo mode. "
                "Set ANTHROPIC_API_KEY or GEMINI_API_KEY (and LLM_PROVIDER=gemini) for AI."
            )

    @property
    def active_model(self) -> str:
        if self.mode == "gemini":
            return GEMINI_MODEL
        if self.mode == "anthropic":
            return CLAUDE_MODEL
        return "none"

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
        if self._anthropic_client is None:
            raise RuntimeError("No Anthropic client available for tool use")

        kwargs: Dict[str, Any] = {
            "model": CLAUDE_MODEL,
            "max_tokens": max_tokens,
            "messages": messages,
            "tools": tools,
        }
        if system:
            kwargs["system"] = system

        logger.info(
            f"[TOOLS] chat_with_tools model={CLAUDE_MODEL} "
            f"tools={[t.get('name') for t in tools]}"
        )
        response = self._anthropic_client.messages.create(**kwargs)
        try:
            from integrations.tracing import observe_span
            with observe_span(
                "anthropic.chat_with_tools",
                input={"message_count": len(messages), "tools": [t.get("name") for t in tools]},
                metadata={"model": CLAUDE_MODEL, "stop_reason": getattr(response, "stop_reason", None)},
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
