from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATASET = ROOT / "dataset" / "twiggy_genie_v1"
WEB = ROOT / "web"
DB_PATH = Path(os.getenv("TWIGGY_DB_PATH", str(ROOT / "data" / "twiggy.db")))

# An explicit high-value order always needs a second confirmation.
HIGH_VALUE_THRESHOLD = 2000
CONFIRMATION_TTL_SECONDS = 600

CITY_CENTERS: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}

DIETS = ("veg", "nonveg", "jain", "eggetarian")
ALLERGENS = ("peanut", "shellfish", "dairy", "gluten", "soy", "egg", "tree_nut")

# Optional LLM planning. The deterministic planner is always available and is
# the default; set GENIE_LLM_API_KEY + GENIE_LLM_BASE_URL to use an OpenAI-compatible
# model with a tool-call ("submit_plan") interface.
LLM_API_KEY = os.getenv("GENIE_LLM_API_KEY", "")
LLM_BASE_URL = os.getenv("GENIE_LLM_BASE_URL", "https://openrouter.ai/api/v1")
LLM_MODEL = os.getenv("GENIE_LLM_MODEL", "openai/gpt-4o-mini")
