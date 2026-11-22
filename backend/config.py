import os
from dotenv import load_dotenv

# Load .env from parent dir (local dev) or current dir (production)
_here = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(_here, '..', '.env'))
load_dotenv(os.path.join(_here, '.env'))  # fallback for production

# ── Core API Keys ──────────────────────────────────────────
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")

# ── Database ───────────────────────────────────────────────
_DB_DIR = os.path.dirname(os.path.abspath(__file__))
_DB_PATH = os.path.join(_DB_DIR, "rivaliq.db")
DATABASE_URL = f"sqlite+aiosqlite:///{_DB_PATH}"
SYNC_DATABASE_URL = f"sqlite:///{_DB_PATH}"
BACKEND_PORT = int(os.getenv("PORT", os.getenv("BACKEND_PORT", "8000")))

# ── LLM provider ───────────────────────────────────────────
# anthropic | gemini  (auto: gemini if only GEMINI_API_KEY is set)
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "").strip().lower()
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-sonnet-4-5-20250929")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
MAX_TOKENS = 4096
USE_GEMINI = bool(GEMINI_API_KEY) and (
    LLM_PROVIDER in ("gemini", "google")
    or (LLM_PROVIDER == "" and not ANTHROPIC_API_KEY)
)

# ── Evaluation thresholds (runtime LLM-as-judge + offline evals) ──
EVAL_THRESHOLDS = {
    "relevance": 0.6,
    "evidence_coverage": 0.5,
    "hallucination_risk": 0.4,
    "actionability": 0.5,
    "freshness": 0.4,
}

# ── Content / groundedness gates (aligned with evals/tests/checks.py) ──
MIN_CHUNK_CHARS = int(os.getenv("MIN_CHUNK_CHARS", "40"))
MIN_PRINTABLE_RATIO = float(os.getenv("MIN_PRINTABLE_RATIO", "0.85"))
SEVERELY_THIN_CHARS = int(os.getenv("SEVERELY_THIN_CHARS", "400"))
SEVERELY_THIN_MAX_THEMES = int(os.getenv("SEVERELY_THIN_MAX_THEMES", "2"))
SEVERELY_THIN_MAX_INSIGHTS = int(os.getenv("SEVERELY_THIN_MAX_INSIGHTS", "3"))
MODERATELY_THIN_CHARS = int(os.getenv("MODERATELY_THIN_CHARS", "2500"))
MODERATELY_THIN_MAX_THEMES = int(os.getenv("MODERATELY_THIN_MAX_THEMES", "3"))
MODERATELY_THIN_MAX_INSIGHTS = int(os.getenv("MODERATELY_THIN_MAX_INSIGHTS", "5"))
MAX_EVIDENCE_PER_INSIGHT = int(os.getenv("MAX_EVIDENCE_PER_INSIGHT", "3"))
# Stage 1 scraper: treat as thin enough to try Firecrawl / flag shallow hubs-PDPs
STATIC_MIN_CHARS = int(os.getenv("STATIC_MIN_CHARS", "800"))
SHALLOW_MIN_CHARS = int(os.getenv("SHALLOW_MIN_CHARS", "1500"))
MIN_UNIQUE_SENTENCES = int(os.getenv("MIN_UNIQUE_SENTENCES", "4"))
MAX_DUP_PARAGRAPH_RATIO = float(os.getenv("MAX_DUP_PARAGRAPH_RATIO", "0.35"))

# ── Firecrawl (Stage 1 paid scrape fallback) ───────────────
FIRECRAWL_API_KEY = os.getenv("FIRECRAWL_API_KEY", "")
FIRECRAWL_BASE_URL = os.getenv("FIRECRAWL_BASE_URL", "https://api.firecrawl.dev/v1")
USE_FIRECRAWL = bool(FIRECRAWL_API_KEY)

# ── Fixture / replay mode (save API credits) ───────────────
USE_FIXTURES = os.getenv("USE_FIXTURES", "").lower() in ("1", "true", "yes")
FIXTURE_RUN_ID = os.getenv("FIXTURE_RUN_ID", "acme_saas_v1")
USE_TOOL_AGENT = os.getenv("USE_TOOL_AGENT", "1").lower() in ("1", "true", "yes")

# ── Eval capture / replay (evals/fixtures/) ────────────────
RIVALIQ_CAPTURE = os.getenv("RIVALIQ_CAPTURE", "").lower() in ("1", "true", "yes")
RIVALIQ_REPLAY = os.getenv("RIVALIQ_REPLAY", "").strip()
RIVALIQ_RUN_ID = os.getenv("RIVALIQ_RUN_ID", "").strip()
if RIVALIQ_CAPTURE or RIVALIQ_REPLAY:
    USE_TOOL_AGENT = False
if USE_GEMINI or LLM_PROVIDER in ("gemini", "google"):
    USE_TOOL_AGENT = False

# ── Langfuse observability ─────────────────────────────────
LANGFUSE_PUBLIC_KEY = os.getenv("LANGFUSE_PUBLIC_KEY", "")
LANGFUSE_SECRET_KEY = os.getenv("LANGFUSE_SECRET_KEY", "")
LANGFUSE_HOST = os.getenv("LANGFUSE_HOST", "https://cloud.langfuse.com")

USE_LANGFUSE = bool(LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY)
