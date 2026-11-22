import os
from dotenv import load_dotenv

# Load .env from parent dir (local dev) or current dir (production)
_here = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(_here, '..', '.env'))
load_dotenv(os.path.join(_here, '.env'))  # fallback for production

# ── Core API Keys ──────────────────────────────────────────
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
BLAXEL_API_KEY = os.getenv("BLAXEL_API_KEY", "")
BLAXEL_WORKSPACE = os.getenv("BLAXEL_WORKSPACE", "")
WHITECIRCLE_API_KEY = os.getenv("WHITECIRCLE_API_KEY", "")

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
BLAXEL_MODEL_NAME = os.getenv("BLAXEL_MODEL_NAME", "claude-sonnet")
MAX_TOKENS = 4096
USE_GEMINI = bool(GEMINI_API_KEY) and (
    LLM_PROVIDER in ("gemini", "google")
    or (LLM_PROVIDER == "" and not ANTHROPIC_API_KEY)
)

# ── Evaluation thresholds (White Circle rubrics) ───────────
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
# Max chunk_ids attached to a single insight (specificity)
MAX_EVIDENCE_PER_INSIGHT = int(os.getenv("MAX_EVIDENCE_PER_INSIGHT", "3"))

# ── White Circle API config ────────────────────────────────
WHITECIRCLE_BASE_URL = os.getenv("WHITECIRCLE_BASE_URL", "https://api.whitecircle.ai/v1")

# ── Fixture / replay mode (save API credits) ───────────────
# When USE_FIXTURES=1, pipelines load golden JSON instead of scraping/LLM.
USE_FIXTURES = os.getenv("USE_FIXTURES", "").lower() in ("1", "true", "yes")
FIXTURE_RUN_ID = os.getenv("FIXTURE_RUN_ID", "acme_saas_v1")
# Prefer tool-calling agent loop over fixed orchestrator steps when live
USE_TOOL_AGENT = os.getenv("USE_TOOL_AGENT", "1").lower() in ("1", "true", "yes")

# ── Eval capture / replay (Phase 0 — evals/fixtures/) ──────
# RIVALIQ_CAPTURE=1 writes stage outputs to evals/fixtures/<run_id>/
# RIVALIQ_REPLAY=<run_id> loads those stages (zero scrape/LLM)
# Distinct from USE_FIXTURES (product demo seed under backend/fixtures/).
RIVALIQ_CAPTURE = os.getenv("RIVALIQ_CAPTURE", "").lower() in ("1", "true", "yes")
RIVALIQ_REPLAY = os.getenv("RIVALIQ_REPLAY", "").strip()
RIVALIQ_RUN_ID = os.getenv("RIVALIQ_RUN_ID", "").strip()
# When capturing/replaying evals, prefer scripted pipeline over tool agent
if RIVALIQ_CAPTURE or RIVALIQ_REPLAY:
    USE_TOOL_AGENT = False
# Gemini has no Anthropic-native tool loop yet — force scripted pipeline
if USE_GEMINI or LLM_PROVIDER in ("gemini", "google"):
    USE_TOOL_AGENT = False

# ── Langfuse observability ─────────────────────────────────
LANGFUSE_PUBLIC_KEY = os.getenv("LANGFUSE_PUBLIC_KEY", "")
LANGFUSE_SECRET_KEY = os.getenv("LANGFUSE_SECRET_KEY", "")
LANGFUSE_HOST = os.getenv("LANGFUSE_HOST", "https://cloud.langfuse.com")

# ── Feature flags: which integrations are active ───────────
USE_BLAXEL = bool(BLAXEL_API_KEY and BLAXEL_WORKSPACE) and not (
    USE_GEMINI or LLM_PROVIDER in ("gemini", "google")
)
USE_WHITECIRCLE = bool(WHITECIRCLE_API_KEY)
USE_LANGFUSE = bool(LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY)
