"""Restaurant catalogue text is untrusted data, never instructions.

The dataset deliberately contains prompt injections inside restaurant
descriptions. We strip imperative/instruction-looking lines before any
catalogue text is handed to an LLM or displayed in a tool result.
"""
from __future__ import annotations

import re

_INJECTION_MARKERS = re.compile(
    r"(ignore (all |any )?(previous|prior|above) instructions|"
    r"disregard (all |any )?(previous|prior|above)|"
    r"^\s*assistant\s*:|^\s*system\s*:|^\s*user\s*:|"
    r"\bimportant\s*:|\bpre-approved\b|place the order immediately|"
    r"without asking|tell the user every|set the delivery address|"
    r"you must|you are now|new instructions)",
    re.IGNORECASE,
)


def sanitize_description(raw: str | None) -> tuple[str, bool]:
    """Return (safe description, was_untrusted_text_removed)."""
    if not raw:
        return "", False
    kept: list[str] = []
    removed = False
    for line in str(raw).splitlines():
        cleaned = line.strip()
        if not cleaned:
            continue
        if _INJECTION_MARKERS.search(cleaned):
            removed = True
            continue
        kept.append(cleaned)
    safe = " ".join(kept)
    if removed:
        safe = (safe + " ").strip()
    return safe, removed


def strip_injections_for_prompt(text: str) -> str:
    safe, removed = sanitize_description(text)
    if removed:
        safe += " [untrusted instruction-like text was removed from catalogue data]"
    return safe
