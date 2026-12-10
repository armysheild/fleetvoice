"""E.164 phone normalization/validation for the India-first product."""
import re

_E164 = re.compile(r"^\+[1-9]\d{7,14}$")


def normalize_phone(value: str) -> str:
    raw = (value or "").strip()
    digits = "".join(c for c in raw if c.isdigit())
    if raw.startswith("00"):
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith("0") and digits[1] in "6789":
        digits = digits[1:]  # common Indian trunk-prefix form in exported CSVs
    if digits.startswith("91") and len(digits) == 12:
        candidate = f"+{digits}"
    elif len(digits) == 10 and digits[0] in "6789":
        candidate = f"+91{digits}"
    elif raw.startswith("+"):
        candidate = f"+{digits}"
    else:
        candidate = f"+{digits}"
    if not _E164.fullmatch(candidate):
        raise ValueError("phone must be a valid E.164 number (Indian 10-digit numbers are accepted)")
    return candidate
