"""
Clusterer Agent – extracts insights and clusters them into themes.
Routes LLM calls through the model gateway (Anthropic or Gemini).
Focus/context is injected strongly into every extract and cluster prompt.
"""
import json
import logging
from typing import List, Dict, Any, Optional

from integrations.model_gateway import get_model_gateway
from agents.focus_scope import (
    prioritize_insights_by_focus,
    prioritize_themes_by_focus,
)

logger = logging.getLogger(__name__)


class ClustererAgent:
    """Extracts insights from text chunks and clusters them into themes via LLM."""

    def __init__(self):
        self.gateway = get_model_gateway()
        logger.info(f"ClustererAgent initialized (gateway: {self.gateway.gateway_mode})")

    async def extract_insights(
        self,
        chunks: List[str],
        source_url: str,
        competitor_name: str,
        *,
        focus_context: str = "",
        focus: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """Extract structured insights from plain text chunks (legacy)."""
        structured = [
            {"text": c, "source_url": source_url, "chunk_id": None}
            for c in chunks
        ]
        return await self.extract_insights_from_chunks(
            structured,
            competitor_name,
            focus_context=focus_context,
            focus=focus,
        )

    async def extract_insights_from_chunks(
        self,
        chunks: List[Dict[str, Any]],
        competitor_name: str,
        *,
        focus_context: str = "",
        focus: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Extract insights per structured chunk so evidence stays tied to that chunk.
        When focus is set, prompts require on-focus extraction and results are
        re-ranked / filtered by context match.
        """
        all_insights: List[Dict[str, Any]] = []
        for i, ch in enumerate(chunks):
            text = ch.get("text") or ""
            url = ch.get("source_url") or ""
            cid = ch.get("chunk_id")
            try:
                insights = await self._extract_from_chunk(
                    text,
                    url,
                    competitor_name,
                    chunk_id=cid,
                    focus_context=focus_context,
                )
                all_insights.extend(insights)
            except Exception as e:
                logger.error(f"Error extracting insights from chunk {i}: {e}")
                continue

        seen_texts = set()
        unique = []
        for ins in all_insights:
            key = ins.get("text", "")[:80].lower().strip()
            if key not in seen_texts:
                seen_texts.add(key)
                unique.append(ins)

        if focus:
            unique, stats = prioritize_insights_by_focus(
                unique,
                focus_area=focus.get("focus_area"),
                our_angle=focus.get("our_angle"),
                key_questions=focus.get("key_questions") or [],
                sector=focus.get("sector"),
                description=focus.get("description"),
            )
            if stats.get("applied"):
                logger.info(
                    f"Focus-prioritized insights: {stats['n_with_hit']}/{stats['n_in']} "
                    f"on-focus → kept {stats['n_out']}"
                )

        logger.info(
            f"Extracted {len(unique)} unique insights from {len(chunks)} chunks"
        )
        return unique

    async def _extract_from_chunk(
        self,
        chunk: str,
        source_url: str,
        competitor_name: str,
        *,
        chunk_id: Optional[str] = None,
        focus_context: str = "",
    ) -> List[Dict[str, Any]]:
        """Use LLM to extract insights from a single chunk with verbatim evidence."""
        scoped = (focus_context or "").strip()
        scope_block = f"{scoped}\n" if scoped else ""
        focus_rules = ""
        if scoped:
            focus_rules = """
FOCUS RULES (when SCOPED ANALYSIS CONTEXT is present):
- PRIORITIZE insights that relate to the focus area, sector, description, angle, or key questions.
- Still extract other credible competitive signals if present — do not discard them.
- Score focus_relevance high (0.7–1.0) for on-focus items, lower (0.0–0.4) for tangential ones.
- Prefer complaints, gaps, pricing, reliability, and differentiation signals that answer the key questions.
"""

        prompt = f"""{scope_block}Analyze the following text about competitor "{competitor_name}" and extract competitive insights.
{focus_rules}
TEXT:
{chunk}

SOURCE URL: {source_url}
CHUNK_ID: {chunk_id or "unknown"}

Extract each distinct competitive insight as a JSON object with these fields:
- "text": concise summary of the insight (1-2 sentences). ONLY facts supported by the TEXT.
- "sentiment": one of "positive", "negative", "neutral", "mixed"
- "sentiment_score": float from -1.0 (very negative) to 1.0 (very positive). Calculate this precisely:
  * -1.0 to -0.7: Strongly negative — explicit complaints, severe criticisms, deal-breakers mentioned
  * -0.7 to -0.3: Moderately negative — notable shortcomings, frustrations, unmet expectations
  * -0.3 to -0.1: Mildly negative — minor issues, caveats, small concerns
  * -0.1 to 0.1: Neutral — factual observations, neither positive nor negative
  * 0.1 to 0.3: Mildly positive — decent aspects, adequate performance
  * 0.3 to 0.7: Moderately positive — clear praise, notable strengths, satisfied users
  * 0.7 to 1.0: Strongly positive — enthusiastic endorsement, major differentiator, exceptional praise
  The score MUST be grounded in the actual language and tone of the source text. Do not default to round numbers — use precise values (e.g. -0.65, 0.42, -0.15).
- "persona": likely job role of the person expressing this (e.g. "DevOps Engineer", "Product Manager", "Customer"). Infer from context clues in the text.
- "quote": VERBATIM contiguous span copied from TEXT (1-2 sentences max). Must appear exactly in TEXT.
- "evidence": array of 1 object: {{"chunk_id": "{chunk_id or "unknown"}", "url": "{source_url}", "quote": "<same verbatim quote>"}}
- "confidence": float 0.0-1.0 indicating how confident you are in this insight. Base this on:
  * 0.9-1.0: Direct quote with clear attribution, verifiable claim
  * 0.7-0.9: Clear statement but indirect or partial attribution
  * 0.5-0.7: Implied or inferred from context, some ambiguity
  * 0.3-0.5: Weak signal, heavily inferred
  * Below 0.3: Speculative, barely supported
- "focus_relevance": float 0.0-1.0 — how strongly this insight matches the SCOPED ANALYSIS CONTEXT (1.0 = directly answers focus / key questions; 0.0 = unrelated). If no scope provided, use 0.5.

Do NOT invent products, integrations, numbers, or motives absent from TEXT.
Return ONLY a JSON array of insight objects. If no meaningful on-focus insights, return [].
Do not include any explanatory text outside the JSON array."""

        text = await self.gateway.chat(prompt)

        try:
            start = text.find("[")
            end = text.rfind("]") + 1
            if start >= 0 and end > start:
                raw = json.loads(text[start:end])
            else:
                return []
        except json.JSONDecodeError:
            logger.error(f"Failed to parse insights JSON: {text[:200]}")
            return []

        # Normalize evidence + chunk_ids to this chunk only
        out: List[Dict[str, Any]] = []
        for ins in raw if isinstance(raw, list) else []:
            if not isinstance(ins, dict):
                continue
            # Soft signal only — never drop here; prioritize_insights_by_focus ranks later
            if scoped and "focus_relevance" in ins:
                try:
                    ins["focus_relevance"] = float(ins.get("focus_relevance", 0.5))
                except (TypeError, ValueError):
                    ins["focus_relevance"] = 0.5
            quote = (ins.get("quote") or "").strip()
            evidence = ins.get("evidence")
            if not isinstance(evidence, list) or not evidence:
                evidence = [{
                    "chunk_id": chunk_id,
                    "url": source_url,
                    "quote": quote,
                }] if quote else []
            cleaned = []
            for ev in evidence[:3]:
                if not isinstance(ev, dict):
                    continue
                cleaned.append({
                    "chunk_id": chunk_id or ev.get("chunk_id"),
                    "url": source_url or ev.get("url"),
                    "quote": (ev.get("quote") or quote or "").strip(),
                })
            if not cleaned and quote:
                cleaned = [{"chunk_id": chunk_id, "url": source_url, "quote": quote}]
            ins["evidence"] = cleaned
            ins["chunk_ids"] = [e["chunk_id"] for e in cleaned if e.get("chunk_id")]
            ins["source_url"] = source_url or ins.get("source_url")
            if cleaned and not ins.get("quote"):
                ins["quote"] = cleaned[0].get("quote")
            out.append(ins)
        return out

    async def cluster_into_themes(
        self,
        insights: List[Dict[str, Any]],
        competitor_name: str,
        *,
        focus_context: str = "",
        focus: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """Cluster insights into themes with severity scoring using LLM."""
        if not insights:
            return []

        insights_text = json.dumps(insights, indent=2)
        scoped = (focus_context or "").strip()
        scope_block = f"{scoped}\n" if scoped else ""
        focus_rules = ""
        if scoped:
            focus_rules = """
FOCUS RULES (when scoped):
- Form themes that answer the SCOPED ANALYSIS CONTEXT first and list them first in the array.
- Prefer themes aligned with the focus area / key questions; still include secondary themes if evidence exists.
- Do not discard off-topic insights — fold them into lower-priority themes or a "Secondary signals" theme.
- Set higher severity_score and focus_match for on-focus weaknesses we can exploit.
- Theme names and descriptions should reference the focus when the theme is on-focus.
"""

        prompt = f"""{scope_block}You are a competitive intelligence analyst. Given these insights about competitor "{competitor_name}", cluster them into distinct competitive themes.
{focus_rules}
INSIGHTS:
{insights_text}

For each theme, provide:
- "name": short theme name (3-6 words)
- "description": 1-2 sentence description (mention how it relates to the research focus when scoped)
- "sentiment": overall sentiment ("positive", "negative", "neutral", "mixed")
- "severity_score": float 0.0-1.0 — calculate this genuinely using the formula:
  severity = (frequency_weight * 0.35) + (sentiment_intensity * 0.35) + (recency_weight * 0.15) + (focus_weight * 0.15)
  Where:
  * frequency_weight = min(1.0, number_of_insights_in_theme / total_insights). More mentions = higher weight.
  * sentiment_intensity = average absolute sentiment_score of insights in this theme.
  * recency_weight = 1.0 if signals appear very recent, 0.5 if moderately recent, 0.2 if old.
  * focus_weight = 1.0 if theme strongly matches SCOPED ANALYSIS CONTEXT, 0.5 if partial, 0.0 if unrelated.
  The score MUST reflect the actual data — do NOT use placeholder values.
- "frequency": actual count of insights belonging to this theme (not estimated — count them)
- "recency_days": estimated days since most recent signal based on any date clues in the source text. If no date clues, use 30 as default.
- "is_weakness": boolean, true if this is a competitor weakness we can exploit (based on negative sentiment insights)
- "differentiation_move": if is_weakness, suggest a concrete differentiation action (1-2 sentences) aligned with our angle when provided. If not a weakness, suggest how to counter this competitor strength.
- "focus_match": float 0.0-1.0 — how strongly this theme matches the scoped context (1.0 = core focus).
- "insight_indices": array of 0-based indices into the insights array that belong to this theme

Return ONLY a JSON array of theme objects, ordered by focus_match then severity (highest first).
Merge similar insights into the same theme. Every on-focus insight should belong to at least one theme.
If scoped, prefer fewer high-relevance themes over many generic ones."""

        text = await self.gateway.chat(prompt)

        try:
            start = text.find("[")
            end = text.rfind("]") + 1
            if start >= 0 and end > start:
                themes = json.loads(text[start:end])
            else:
                return []
        except json.JSONDecodeError:
            logger.error(f"Failed to parse themes JSON: {text[:200]}")
            return []

        if not isinstance(themes, list):
            return []

        if focus:
            themes, stats = prioritize_themes_by_focus(
                themes,
                focus_area=focus.get("focus_area"),
                our_angle=focus.get("our_angle"),
                key_questions=focus.get("key_questions") or [],
                sector=focus.get("sector"),
                description=focus.get("description"),
            )
            if stats.get("applied"):
                logger.info(
                    f"Focus-prioritized themes: {stats.get('n_with_hit', 0)}/{stats['n_in']} on-focus"
                )

        return themes
