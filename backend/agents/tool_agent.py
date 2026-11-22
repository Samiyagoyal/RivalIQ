"""
Tool-calling competitive research agent.

Uses Claude native tool use to decide when to fetch, extract, cluster, write, and evaluate —
instead of a fixed Collect → Cluster script. Existing agent classes are thin tool backends.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

from integrations.model_gateway import get_model_gateway
from integrations.tracing import observe_span
from agents.collector import CollectorAgent
from agents.clusterer import ClustererAgent
from agents.writer import WriterAgent
from agents.evaluator import EvaluatorAgent

logger = logging.getLogger(__name__)

MAX_TOOL_ROUNDS = 8

TOOL_DEFINITIONS = [
    {
        "name": "fetch_url",
        "description": "Fetch a public URL and return extracted text plus detected source type.",
        "input_schema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "HTTP(S) URL to fetch"},
            },
            "required": ["url"],
        },
    },
    {
        "name": "research_suggest_urls",
        "description": "Suggest research URLs and snippets for a competitor (heuristic + LLM URL discovery).",
        "input_schema": {
            "type": "object",
            "properties": {
                "competitor_name": {"type": "string"},
                "sector": {"type": "string"},
            },
            "required": ["competitor_name"],
        },
    },
    {
        "name": "extract_insights",
        "description": "Extract structured competitive insights from text chunks about a competitor.",
        "input_schema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Source text to analyze"},
                "source_url": {"type": "string"},
                "competitor_name": {"type": "string"},
            },
            "required": ["text", "competitor_name"],
        },
    },
    {
        "name": "cluster_themes",
        "description": "Cluster a list of insights into themes with severity and weakness flags.",
        "input_schema": {
            "type": "object",
            "properties": {
                "insights": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "Insight objects with text, sentiment, quote, etc.",
                },
                "competitor_name": {"type": "string"},
            },
            "required": ["insights", "competitor_name"],
        },
    },
    {
        "name": "generate_artifact",
        "description": "Draft a battlecard, messaging, or roadmap artifact for a theme.",
        "input_schema": {
            "type": "object",
            "properties": {
                "action_type": {
                    "type": "string",
                    "enum": ["battlecard", "messaging", "roadmap"],
                },
                "theme": {"type": "object"},
                "insights": {"type": "array", "items": {"type": "object"}},
                "competitor_name": {"type": "string"},
            },
            "required": ["action_type", "theme", "insights", "competitor_name"],
        },
    },
    {
        "name": "evaluate_artifact",
        "description": "Score an artifact on the 5 quality rubrics.",
        "input_schema": {
            "type": "object",
            "properties": {
                "artifact_content": {"type": "string"},
                "artifact_type": {"type": "string"},
                "theme": {"type": "object"},
                "insights": {"type": "array", "items": {"type": "object"}},
                "citations_json": {"type": "string"},
            },
            "required": ["artifact_content", "artifact_type", "theme", "insights"],
        },
    },
    {
        "name": "finish_ingest",
        "description": (
            "Call when ingestion analysis is complete. Pass the final insights and themes "
            "to persist. insight_indices on each theme must index into the insights array."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "insights": {"type": "array", "items": {"type": "object"}},
                "themes": {"type": "array", "items": {"type": "object"}},
                "summary": {"type": "string"},
            },
            "required": ["insights", "themes"],
        },
    },
]


class ToolCallingAgent:
    """Claude tool-use loop for competitive research."""

    def __init__(self):
        self.gateway = get_model_gateway()
        self.collector = CollectorAgent()
        self.clusterer = ClustererAgent()
        self.writer = WriterAgent()
        self.evaluator = EvaluatorAgent()
        self.tool_log: List[Dict[str, Any]] = []

    async def run_ingest(
        self,
        competitor_name: str,
        *,
        urls: Optional[List[str]] = None,
        raw_texts: Optional[List[str]] = None,
        sector: str = "",
    ) -> Dict[str, Any]:
        """
        Agent-driven ingest: fetch URLs / use raw text → extract → cluster → finish_ingest.
        Returns {insights, themes, summary, tool_calls}.
        """
        urls = urls or []
        raw_texts = raw_texts or []
        self.tool_log = []

        system = (
            "You are RivalIQ's competitive research agent. Use tools to fetch sources, "
            "extract insights, cluster themes, then call finish_ingest with the final results. "
            "Prefer evidence-backed weakness themes. Do not invent URLs you have not fetched."
        )
        user = (
            f"Analyze competitor '{competitor_name}'"
            + (f" (sector: {sector})" if sector else "")
            + ".\n"
        )
        if urls:
            user += f"Fetch and analyze these URLs: {json.dumps(urls)}\n"
        if raw_texts:
            user += f"Also analyze this pasted text (first 4000 chars):\n{raw_texts[0][:4000]}\n"
        if not urls and not raw_texts:
            user += "No URLs provided — use research_suggest_urls then fetch top results.\n"
        user += "When done, call finish_ingest with insights and themes."

        messages: List[Dict[str, Any]] = [{"role": "user", "content": user}]
        final: Dict[str, Any] = {"insights": [], "themes": [], "summary": "", "tool_calls": []}

        with observe_span(
            "tool_agent.run_ingest",
            input={"competitor": competitor_name, "urls": urls},
            metadata={"sector": sector},
        ) as root_span:
            for round_i in range(MAX_TOOL_ROUNDS):
                response = await self.gateway.chat_with_tools(
                    messages, TOOL_DEFINITIONS, system=system, max_tokens=4096
                )
                if response.stop_reason == "end_turn" and not any(
                    getattr(b, "type", None) == "tool_use" for b in response.content
                ):
                    # Model finished without finish_ingest — try to parse text
                    text_parts = [
                        b.text for b in response.content if getattr(b, "type", None) == "text"
                    ]
                    final["summary"] = "\n".join(text_parts)[:2000]
                    break

                tool_uses = [
                    b for b in response.content if getattr(b, "type", None) == "tool_use"
                ]
                if not tool_uses:
                    break

                # Append assistant turn
                messages.append({"role": "assistant", "content": response.content})
                tool_results = []
                finished = False

                for block in tool_uses:
                    name = block.name
                    tool_input = block.input if isinstance(block.input, dict) else {}
                    result = await self._dispatch(name, tool_input)
                    self.tool_log.append({"tool": name, "input": tool_input, "ok": True})
                    tool_results.append({
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": json.dumps(result)[:12000],
                    })
                    if name == "finish_ingest":
                        final["insights"] = result.get("insights", tool_input.get("insights", []))
                        final["themes"] = result.get("themes", tool_input.get("themes", []))
                        final["summary"] = result.get("summary", tool_input.get("summary", ""))
                        finished = True

                messages.append({"role": "user", "content": tool_results})
                if finished:
                    break

                logger.info(f"[TOOL_AGENT] round {round_i + 1} tools={[t.name for t in tool_uses]}")

            final["tool_calls"] = self.tool_log
            update = getattr(root_span, "update", None)
            if callable(update):
                update(output={
                    "insights": len(final["insights"]),
                    "themes": len(final["themes"]),
                    "tool_calls": len(self.tool_log),
                })

        return final

    async def _dispatch(self, name: str, tool_input: Dict[str, Any]) -> Dict[str, Any]:
        with observe_span(f"tool.{name}", input=tool_input) as span:
            try:
                result = await self._run_tool(name, tool_input)
                update = getattr(span, "update", None)
                if callable(update):
                    # Keep span payloads small
                    preview = result
                    if isinstance(result, dict):
                        preview = {
                            k: (v if k not in ("text", "content", "raw_content") else str(v)[:500])
                            for k, v in result.items()
                        }
                    update(output=preview)
                return result
            except Exception as e:
                logger.error(f"Tool {name} failed: {e}")
                err = {"error": str(e)[:500]}
                update = getattr(span, "update", None)
                if callable(update):
                    update(output=err)
                return err

    async def _run_tool(self, name: str, tool_input: Dict[str, Any]) -> Dict[str, Any]:
        if name == "fetch_url":
            url = tool_input["url"]
            text, stype = await self.collector.fetch_url(url)
            text = self.collector.redact_pii(text)
            return {"url": url, "source_type": stype, "text": text[:8000], "chars": len(text)}

        if name == "research_suggest_urls":
            results = await self.collector.research_competitor(
                tool_input["competitor_name"], tool_input.get("sector", "")
            )
            return {"results": results[:10]}

        if name == "extract_insights":
            insights = await self.clusterer.extract_insights(
                [tool_input["text"][:12000]],
                tool_input.get("source_url", "unknown"),
                tool_input["competitor_name"],
            )
            return {"insights": insights}

        if name == "cluster_themes":
            themes = await self.clusterer.cluster_into_themes(
                tool_input["insights"], tool_input["competitor_name"]
            )
            return {"themes": themes}

        if name == "generate_artifact":
            art = await self.writer.generate_artifact(
                tool_input["action_type"],
                tool_input["theme"],
                tool_input["insights"],
                tool_input["competitor_name"],
            )
            return art

        if name == "evaluate_artifact":
            scores = await self.evaluator.evaluate_artifact(
                tool_input["artifact_content"],
                tool_input["artifact_type"],
                tool_input["theme"],
                tool_input["insights"],
                tool_input.get("citations_json", "[]"),
            )
            return scores

        if name == "finish_ingest":
            return {
                "insights": tool_input.get("insights", []),
                "themes": tool_input.get("themes", []),
                "summary": tool_input.get("summary", "done"),
                "status": "ok",
            }

        return {"error": f"Unknown tool: {name}"}
