"""
Collector Agent – fetches and parses public web sources, PDFs, and internet research.

Stage 1 scrape chain (same URL, no hub follow):
  httpx → Trafilatura (BS4 fallback) → quality gate → Firecrawl if thin → gate again
"""
import io
import json
import re
import logging
import urllib.parse
from typing import Any, List, Dict, Optional, Tuple

import httpx
from bs4 import BeautifulSoup
from pypdf import PdfReader

from integrations.model_gateway import get_model_gateway
from config import STATIC_MIN_CHARS, USE_FIRECRAWL

logger = logging.getLogger(__name__)


def normalize_fetch_url(url: str) -> str:
    """Rewrite www/new Reddit to old.reddit.com for more scrapable HTML."""
    try:
        parsed = urllib.parse.urlparse(url)
        host = (parsed.netloc or "").lower()
        if host in ("www.reddit.com", "reddit.com", "new.reddit.com"):
            return urllib.parse.urlunparse(
                parsed._replace(netloc="old.reddit.com")
            )
    except Exception:
        pass
    return url

# ── URL type detection ───────────────────────────────────────
SOURCE_PATTERNS = {
    "reddit": [r"reddit\.com", r"old\.reddit\.com"],
    "g2": [r"g2\.com"],
    "capterra": [r"capterra\.com"],
    "trustpilot": [r"trustpilot\.com"],
    "forum": [r"community\.", r"forum\.", r"discuss\."],
    "blog": [r"blog\.", r"/blog/"],
    "pricing": [r"/pricing", r"/plans"],
}


def detect_source_type(url: str) -> str:
    url_lower = url.lower()
    for source_type, patterns in SOURCE_PATTERNS.items():
        for pattern in patterns:
            if re.search(pattern, url_lower):
                return source_type
    return "web"


class CollectorAgent:
    """Fetches, parses, and chunks text from public URLs, PDFs, or raw text."""

    CHUNK_SIZE = 800  # tokens ~= words * 1.3
    CHUNK_OVERLAP = 100

    # Realistic browser headers to avoid 403
    HEADERS = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/122.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        # Avoid brotli ('br') unless brotli codec is installed — otherwise body stays binary junk
        "Accept-Encoding": "gzip, deflate",
        "DNT": "1",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
        "Cache-Control": "max-age=0",
    }

    # ── URL Fetching ──────────────────────────────────────────

    async def fetch_url(self, url: str) -> Tuple[str, str]:
        """Fetch a URL and return (text_content, source_type). Handles HTML and PDF."""
        result = await self.scrape_url(url)
        if not result.get("ok") or not (result.get("text") or "").strip():
            err = result.get("error") or "No meaningful content extracted"
            raise ValueError(f"{err} ({url})")
        return result["text"], result.get("source_type") or detect_source_type(url)

    async def scrape_url(self, url: str) -> Dict[str, Any]:
        """
        Stage 1 scrape chain for a single URL (no hub follow).

        Returns dict with text, source_type, scrape_method, quality_status,
        usable_chars, printable_ratio, http_status, error_class, url, ok.
        """
        from agents.content_gate import assess_source_text

        fetch_url = normalize_fetch_url(url)
        source_type = detect_source_type(fetch_url)
        base: Dict[str, Any] = {
            "url": fetch_url,
            "requested_url": url,
            "source_type": source_type,
            "ok": False,
            "text": "",
            "scrape_method": None,
            "quality_status": "failed",
            "usable_chars": 0,
            "printable_ratio": 0.0,
            "http_status": None,
            "error_class": None,
            "error": None,
            "publish_date": None,
        }

        html: Optional[str] = None
        try:
            async with httpx.AsyncClient(
                timeout=30.0,
                follow_redirects=True,
                headers=self.HEADERS,
                http2=False,
            ) as client:
                resp = await client.get(fetch_url)
                base["http_status"] = resp.status_code
                resp.raise_for_status()
                content_type = resp.headers.get("content-type", "").lower()

                if "application/pdf" in content_type or fetch_url.lower().endswith(".pdf"):
                    text, stype = self.extract_pdf(
                        resp.content, filename=fetch_url.split("/")[-1] or "remote.pdf"
                    )
                    base["source_type"] = stype
                    base["scrape_method"] = "pypdf"
                    return self._finalize_scrape(base, text, fetch_url)

                if "text/html" not in content_type and "application/xhtml" not in content_type:
                    # still try as HTML if body looks like it
                    if not resp.text or "<html" not in resp.text[:500].lower():
                        base["error_class"] = "non_html"
                        base["error"] = f"Unsupported content-type: {content_type}"
                        return base

                html = resp.text

        except httpx.HTTPStatusError as e:
            code = e.response.status_code if e.response is not None else None
            base["http_status"] = code
            base["error_class"] = "403" if code == 403 else "failed"
            base["error"] = f"HTTP {code} fetching {fetch_url}"
            logger.error(base["error"])
            # Fall through to Firecrawl if enabled
            html = None
        except httpx.RequestError as e:
            base["error_class"] = "timeout" if "timeout" in str(e).lower() else "failed"
            base["error"] = f"Could not reach {fetch_url}: {e}"
            logger.error(base["error"])
            html = None

        text = ""
        method = "bs4"
        if html:
            text, method = self._extract_html(html, source_type, fetch_url)
            base["scrape_method"] = method
            quality = assess_source_text(text, fetch_url)
            base.update({
                k: quality[k]
                for k in (
                    "quality_status",
                    "usable_chars",
                    "printable_ratio",
                    "error_class",
                    "url_class",
                    "dup_paragraph_ratio",
                    "unique_sentence_count",
                    "shallow",
                    "needs_firecrawl",
                )
                if k in quality
            })
            if quality.get("gate_ok") and not quality.get("needs_firecrawl"):
                return self._finalize_scrape(base, text, fetch_url)
            # thin/shallow/short → try Firecrawl before giving up
            if not USE_FIRECRAWL:
                return self._finalize_scrape(base, text, fetch_url)

        if USE_FIRECRAWL and (
            not text
            or len(text.strip()) < STATIC_MIN_CHARS
            or base.get("needs_firecrawl")
            or base.get("error_class") in ("403", "failed", "timeout", "non_html")
        ):
            from integrations.firecrawl_client import firecrawl_scrape

            fc = await firecrawl_scrape(fetch_url)
            if fc.get("ok") and fc.get("text"):
                base["scrape_method"] = "firecrawl"
                if fc.get("http_status"):
                    base["http_status"] = fc["http_status"]
                meta = fc.get("metadata") or {}
                pub = meta.get("publishedTime") or meta.get("publication_date")
                if pub:
                    base["publish_date"] = str(pub)[:64]
                return self._finalize_scrape(base, fc["text"], fetch_url)
            if not text:
                base["error"] = fc.get("error") or base.get("error") or "Firecrawl failed"
                base["error_class"] = fc.get("error_class") or base.get("error_class") or "empty"
                return base

        return self._finalize_scrape(base, text, fetch_url)

    def _finalize_scrape(
        self, base: Dict[str, Any], text: str, url: str
    ) -> Dict[str, Any]:
        from agents.content_gate import assess_source_text

        text = (text or "").strip()
        quality = assess_source_text(text, url)
        base["text"] = text
        base["ok"] = quality.get("gate_ok", False) or (
            quality.get("quality_status") in ("usable",) and bool(text)
        )
        # Allow thin/shallow text through to storage so gates can flag honestly;
        # orchestrator refuses confident artifacts via assess_content.
        if text and len(text) >= 20:
            base["ok"] = True
        base["quality_status"] = quality.get("quality_status")
        base["usable_chars"] = quality.get("usable_chars", 0)
        base["printable_ratio"] = quality.get("printable_ratio", 0.0)
        base["url_class"] = quality.get("url_class")
        base["dup_paragraph_ratio"] = quality.get("dup_paragraph_ratio")
        base["unique_sentence_count"] = quality.get("unique_sentence_count")
        base["shallow"] = quality.get("shallow")
        if quality.get("error_class") and not base.get("error_class"):
            base["error_class"] = quality.get("error_class")
        if not text:
            base["ok"] = False
            base["error"] = base.get("error") or "No meaningful content extracted"
            base["error_class"] = base.get("error_class") or "empty"
        return base

    def _extract_html(
        self, html: str, source_type: str, url: str
    ) -> Tuple[str, str]:
        """Trafilatura first for generic pages; site-specific BS4 for reddit/reviews."""
        if source_type in ("reddit", "g2", "capterra", "trustpilot"):
            text = self._extract_text(html, source_type)
            return text, "bs4"

        # Trafilatura main-text
        try:
            import trafilatura

            extracted = trafilatura.extract(
                html,
                url=url,
                include_comments=False,
                include_tables=True,
                favor_recall=False,
            )
            if extracted and len(extracted.strip()) >= 50:
                return extracted.strip(), "static_trafilatura"
        except Exception as e:
            logger.debug(f"trafilatura failed for {url}: {e}")

        text = self._extract_text(html, source_type)
        return text, "bs4"

    # ── HTML Text Extraction ─────────────────────────────────

    def _meta_fallback_text(self, soup: BeautifulSoup) -> str:
        """Title + meta/OG descriptions — used when body is an empty SPA shell."""
        parts: List[str] = []
        title = soup.find("title")
        if title:
            t = title.get_text(strip=True)
            if t:
                parts.append(t)
        for meta in soup.find_all("meta"):
            name = (meta.get("name") or meta.get("property") or "").lower()
            content = (meta.get("content") or "").strip()
            if not content:
                continue
            if name in (
                "description",
                "og:description",
                "og:title",
                "twitter:description",
                "twitter:title",
            ):
                if content not in parts:
                    parts.append(content)
        return "\n".join(parts)

    def _extract_text(self, html: str, source_type: str) -> str:
        """Parse HTML and extract meaningful text based on source type."""
        soup = BeautifulSoup(html, "html.parser")
        meta_text = self._meta_fallback_text(soup)

        # Remove non-content elements
        for tag in soup(["script", "style", "nav", "footer", "header", "aside", "noscript", "svg", "img", "iframe"]):
            tag.decompose()

        if source_type == "reddit":
            text = self._extract_reddit(soup)
        elif source_type in ("g2", "capterra", "trustpilot"):
            text = self._extract_reviews(soup)
        else:
            text = self._extract_generic(soup)

        # JS-heavy homepages often ship almost no body text; keep meta as last resort
        if (not text or len(text.strip()) < 50) and meta_text and len(meta_text.strip()) >= 50:
            return meta_text
        return text

    def _extract_reddit(self, soup: BeautifulSoup) -> str:
        """Extract Reddit post and comments."""
        parts = []
        title = soup.find("h1")
        if title:
            parts.append(f"Title: {title.get_text(strip=True)}")

        for div in soup.find_all(["div", "p", "span"], class_=re.compile(
            r"(md|RichTextJSON|Comment|usertext-body|entry)", re.I
        )):
            text = div.get_text(separator=" ", strip=True)
            if len(text) > 20:
                parts.append(text)

        if not parts:
            parts = [p.get_text(strip=True) for p in soup.find_all("p") if len(p.get_text(strip=True)) > 20]

        return "\n\n".join(parts[:100])

    def _extract_reviews(self, soup: BeautifulSoup) -> str:
        """Extract review content from G2, Capterra, etc."""
        parts = []
        for review in soup.find_all(class_=re.compile(r"(review|testimonial|feedback)", re.I)):
            text = review.get_text(separator=" ", strip=True)
            if len(text) > 30:
                parts.append(text)

        if not parts:
            parts = [p.get_text(strip=True) for p in soup.find_all("p") if len(p.get_text(strip=True)) > 30]

        return "\n\n".join(parts[:80])

    def _extract_generic(self, soup: BeautifulSoup) -> str:
        """Generic text extraction."""
        main = soup.find("main") or soup.find("article") or soup.find("body")
        if main:
            text = main.get_text(separator="\n", strip=True)
        else:
            text = soup.get_text(separator="\n", strip=True)

        lines = [line.strip() for line in text.split("\n") if line.strip()]
        return "\n".join(lines[:300])

    # ── Text Chunking ────────────────────────────────────────

    def chunk_text(self, text: str) -> List[str]:
        """Split text into overlapping chunks for processing."""
        words = text.split()
        if len(words) <= self.CHUNK_SIZE:
            return [text]

        chunks = []
        start = 0
        while start < len(words):
            end = start + self.CHUNK_SIZE
            chunk = " ".join(words[start:end])
            chunks.append(chunk)
            start = end - self.CHUNK_OVERLAP
            if start >= len(words):
                break

        return chunks

    def build_structured_chunks(
        self,
        text: str,
        *,
        source_url: str,
        run_id: str = "run",
        start_index: int = 0,
        fetched_at=None,
        apply_content_gate: bool = True,
    ):
        """
        Chunk text and attach stable IDs (chunk_id, source_url, fetched_at).
        When apply_content_gate=True, drops short/non-printable chunks.
        """
        from evals_capture.ids import assign_chunk_ids
        from agents.content_gate import filter_usable_chunks

        structured = assign_chunk_ids(
            self.chunk_text(text),
            source_url=source_url,
            fetched_at=fetched_at,
            run_id=run_id,
            start_index=start_index,
        )
        if apply_content_gate:
            usable, drops = filter_usable_chunks(structured)
            if drops:
                logger.info(f"content_gate dropped {len(drops)} chunks for {source_url}")
            return usable
        return structured

    # ── PDF Extraction ───────────────────────────────────────

    def extract_pdf(self, file_bytes: bytes, filename: str = "upload.pdf") -> Tuple[str, str]:
        """Extract text from a PDF file (bytes). Returns (text, source_type)."""
        try:
            reader = PdfReader(io.BytesIO(file_bytes))
        except Exception as e:
            raise ValueError(f"Could not read PDF '{filename}': {str(e)}")

        if len(reader.pages) == 0:
            raise ValueError(f"PDF '{filename}' has no pages")

        parts = []
        for i, page in enumerate(reader.pages):
            text = page.extract_text()
            if text and text.strip():
                parts.append(f"--- Page {i + 1} ---\n{text.strip()}")

        if not parts:
            raise ValueError(f"No extractable text found in PDF '{filename}'. It may be image-based (scanned).")

        full_text = "\n\n".join(parts)

        # Truncate very large PDFs
        if len(full_text) > 50000:
            logger.warning(f"PDF '{filename}' truncated from {len(full_text)} to 50000 chars")
            full_text = full_text[:50000] + "\n\n[... truncated ...]"

        return full_text, "pdf"

    # ── Internet Research ────────────────────────────────────

    async def research_competitor(
        self,
        competitor_name: str,
        sector: str = "",
        num_results: int = 8,
        *,
        description: str = "",
        focus_area: str = "",
        our_angle: str = "",
        key_questions: Optional[List[str]] = None,
    ) -> List[Dict[str, str]]:
        """
        Research a competitor by:
        1. Asking the LLM for specific, publicly accessible URLs about this company
        2. Constructing known review/comparison page URLs
        Returns a list of {title, url, snippet} results.
        Uses sector / description / focus to keep discovery on-topic.
        """
        results = []
        seen_urls = set()

        # Strategy 1: Known review/comparison site URL patterns
        known_urls = self._build_known_urls(competitor_name, sector)
        for entry in known_urls:
            if entry["url"] not in seen_urls:
                seen_urls.add(entry["url"])
                results.append(entry)

        # Strategy 2: Ask LLM for high-value research URLs (with company context)
        try:
            ai_urls = await self._ask_claude_for_urls(
                competitor_name,
                sector,
                description=description,
                focus_area=focus_area,
                our_angle=our_angle,
                key_questions=key_questions or [],
            )
            for entry in ai_urls:
                if entry["url"] not in seen_urls:
                    seen_urls.add(entry["url"])
                    results.append(entry)
        except Exception as e:
            logger.warning(f"LLM URL discovery failed: {e}")

        logger.info(
            f"Research for '{competitor_name}' "
            f"(sector={sector or '-'}, focus={focus_area or '-'}): "
            f"{len(results)} candidate URLs generated"
        )
        return results[:num_results]

    def _build_known_urls(self, name: str, sector: str) -> List[Dict[str, str]]:
        """Build URLs from known review/comparison sites."""
        slug = name.lower().replace(" ", "-").replace(".", "")
        entries = []

        # Company's own website
        for domain_guess in [f"www.{slug}.com", f"{slug}.com"]:
            entries.append({
                "title": f"{name} — Official Website",
                "url": f"https://{domain_guess}",
                "snippet": f"Official website for {name}",
            })

        # TrustRadius (usually accessible)
        entries.append({
            "title": f"{name} Reviews - TrustRadius",
            "url": f"https://www.trustradius.com/products/{slug}/reviews",
            "snippet": f"User reviews and ratings for {name}",
        })

        # PeerSpot (formerly IT Central Station)
        entries.append({
            "title": f"{name} Reviews - PeerSpot",
            "url": f"https://www.peerspot.com/products/{slug}-reviews",
            "snippet": f"Enterprise reviews for {name}",
        })

        # Reddit search
        entries.append({
            "title": f"Reddit discussions about {name}",
            "url": f"https://old.reddit.com/search/?q={urllib.parse.quote(name)}&sort=relevance&t=year",
            "snippet": f"Reddit posts about {name} from the past year",
        })

        # News/blog sources
        entries.append({
            "title": f"{name} - TechCrunch",
            "url": f"https://techcrunch.com/tag/{slug}/",
            "snippet": f"TechCrunch articles about {name}",
        })

        return entries

    async def _ask_claude_for_urls(
        self,
        name: str,
        sector: str,
        *,
        description: str = "",
        focus_area: str = "",
        our_angle: str = "",
        key_questions: Optional[List[str]] = None,
    ) -> List[Dict[str, str]]:
        """Ask LLM to suggest specific, publicly accessible URLs."""
        gateway = get_model_gateway()

        context_bits = []
        if sector:
            context_bits.append(f"Sector/industry: {sector}")
        if description:
            context_bits.append(f"Company context: {description}")
        if focus_area:
            context_bits.append(f"Research focus (prioritize URLs relevant to this): {focus_area}")
        if our_angle:
            context_bits.append(f"Our competitive angle: {our_angle}")
        if key_questions:
            context_bits.append(
                "Key questions to answer:\n- " + "\n- ".join(key_questions[:8])
            )
        context_block = "\n".join(context_bits) if context_bits else "No extra context provided."

        prompt = f"""I need to research the company "{name}" for competitive intelligence.

{context_block}

Suggest 6-8 specific, real, publicly accessible URLs where I can find:
- Customer reviews, complaints, and feedback
- Product comparisons and alternatives
- Pricing information and criticism
- Recent news about problems or changes
- Technical documentation or status pages

Bias URLs toward the research focus and sector above. Do NOT suggest unrelated products that merely share a similar brand name.

For each URL, provide:
- "title": brief description
- "url": the full URL (must be real, publicly accessible pages — no paywalled or login-required content)
- "snippet": what competitive intelligence I can find there

Return ONLY a JSON array. URLs must be specific, real pages (not search result pages). Prefer:
- TrustRadius, PeerSpot, AlternativeTo, StackShare, ProductHunt
- Official status/changelog pages
- Reddit threads (use old.reddit.com for reliability)
- Blog comparison posts from known tech blogs
- Company's own pricing and feature pages"""

        try:
            text = await gateway.chat(prompt, max_tokens=2048)
            start = text.find("[")
            end = text.rfind("]") + 1
            if start >= 0 and end > start:
                urls = json.loads(text[start:end])
                # Validate each entry
                valid = []
                for u in urls:
                    if isinstance(u, dict) and u.get("url", "").startswith("http"):
                        valid.append({
                            "title": u.get("title", ""),
                            "url": u["url"],
                            "snippet": u.get("snippet", ""),
                        })
                return valid
            return []
        except Exception as e:
            logger.error(f"LLM URL discovery failed: {e}")
            return []

    async def fetch_research_results(
        self, results: List[Dict[str, str]], max_fetch: int = 8
    ) -> List[Tuple[str, str, str]]:
        """
        Fetch the top research URLs and extract text.
        Returns list of (text, source_type, url).
        Skips URLs that fail (403, timeout, etc.) and continues.
        """
        fetched = []
        for result in results[:max_fetch]:
            url = result["url"]
            try:
                text, stype = await self.fetch_url(url)
                fetched.append((text, stype, url))
                logger.info(f"Successfully fetched research URL: {url} ({len(text)} chars)")
            except Exception as e:
                logger.warning(f"Could not fetch research result {url}: {e}")
                # Use the snippet as a lightweight fallback source
                snippet = result.get("snippet", "")
                if snippet and len(snippet) > 30:
                    fetched.append((
                        f"Title: {result.get('title', '')}\nURL: {url}\n\n{snippet}",
                        "web_snippet",
                        url,
                    ))
        logger.info(f"Fetched {len(fetched)} of {min(max_fetch, len(results))} research URLs")
        return fetched

    # ── Raw Text + PII ───────────────────────────────────────

    def parse_raw_text(self, text: str) -> Tuple[str, str]:
        """Handle raw text input (manual paste)."""
        cleaned = text.strip()
        if len(cleaned) < 20:
            raise ValueError("Text too short to extract meaningful insights (minimum 20 characters)")
        return cleaned, "manual"

    def redact_pii(self, text: str) -> str:
        """Basic PII redaction: emails, phone numbers, SSNs."""
        # Email
        text = re.sub(r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b', '[EMAIL_REDACTED]', text)
        # Phone (various formats)
        text = re.sub(r'\b(\+?1?[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b', '[PHONE_REDACTED]', text)
        # SSN-like
        text = re.sub(r'\b\d{3}-\d{2}-\d{4}\b', '[SSN_REDACTED]', text)
        return text
