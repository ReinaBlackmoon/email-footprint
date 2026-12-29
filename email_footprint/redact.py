from __future__ import annotations

import re

_URL = re.compile(r"https?://\S+")
_LONG_TOKEN = re.compile(r"\b[A-Za-z0-9_-]{32,}\b")
_LABELED_CODE = re.compile(
    r"(?i)\b(verification code|security code|login code|one[- ]time(?: password)?|otp|pin|passcode)\b"
    r"(\s*(?:is|:)?\s*)([A-Za-z0-9-]{4,16})"
)
_NUMERIC_CODE = re.compile(
    r"(?i)\b(code|κωδικός|κωδικος)\b(\s*(?:is|είναι|ειναι|:)?\s*)(\d{4,8})\b"
)


def redact(text: str) -> str:
    """Remove links and one-time codes from text that will be saved."""
    if not text:
        return ""
    cleaned = _URL.sub("[link]", text)
    cleaned = _LABELED_CODE.sub(r"\1\2[redacted]", cleaned)
    cleaned = _NUMERIC_CODE.sub(r"\1\2[redacted]", cleaned)
    cleaned = _LONG_TOKEN.sub("[redacted]", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()
