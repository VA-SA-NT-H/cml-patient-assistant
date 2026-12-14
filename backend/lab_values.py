"""Shared lab-value parsing for warnings and milestones.

Single source of truth for turning a stored lab value string into a
number. Handles censored forms ("<0.0032" -> 0.0032) and returns None
for anything unparseable (empty, "[decryption error]", "ND", ...) so
callers can skip the row instead of crashing.
"""
from datetime import datetime
from decimal import Decimal, InvalidOperation
import re


def parse_lab_numeric(value) -> float | None:
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    s = s.replace(",", "")
    if s.startswith(">"):
        # ">1.0" means strictly above the bound; the bound itself must not
        # be used as the value (would falsely satisfy <= threshold tests).
        return None
    body = s[1:] if s[0] == "<" else s
    if body.upper() in ("ND", "NOT DETECTED", "UNDETECTABLE"):
        return None
    m = re.match(r"^(-?\d+(?:\.\d+)?)(?:[a-zA-Z/%]*)$", body)
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


# --- unit canonicalization (P2-2) ---------------------------------------------
# Canonical scale per test_type; aliases map normalized-unit -> multiplier
# applied to the numeric value. Unknown units for known types are REJECTED
# (422 at the API layer) because warnings/milestones assume canonical scale.
# Custom/unknown test_types pass through untouched (no thresholds apply).

def _normalize_unit(unit: str) -> str:
    u = str(unit or "").strip().lower()
    u = u.replace("µ", "u").replace("μ", "u").replace("×", "x")
    u = u.replace("⁹", "^9").replace("³", "^3").replace("⁶", "^6").replace("¹²", "^12")
    return u.replace(" ", "")


_PERCENT = ("%is", "%", "")
_COUNTS_PER_UL = {"k/ul": Decimal(1), "x10^9/l": Decimal(1), "10^9/l": Decimal(1),
                 "x10^3/ul": Decimal(1), "10^3/ul": Decimal(1), "g/l": Decimal(1), "": Decimal(1),
                 "/ul": Decimal("0.001"), "cells/ul": Decimal("0.001"),
                 "/mm3": Decimal("0.001"), "cells/mm3": Decimal("0.001")}

CANONICAL_UNITS: dict[str, tuple[str, dict[str, Decimal]]] = {
    "bcr_abl1": ("%", {a: Decimal(1) for a in _PERCENT}),
    "blast_percentage": ("%", {a: Decimal(1) for a in _PERCENT}),
    "basophils": ("%", {a: Decimal(1) for a in _PERCENT}),
    "eosinophils": ("%", {a: Decimal(1) for a in _PERCENT}),
    "cbc_wbc": ("K/µL", _COUNTS_PER_UL),
    "cbc_platelets": ("K/µL", _COUNTS_PER_UL),
    "cbc_rbc": ("M/µL", {"m/ul": Decimal(1), "x10^6/ul": Decimal(1), "10^6/ul": Decimal(1),
                         "x10^12/l": Decimal(1), "10^12/l": Decimal(1),
                         "": Decimal(1), "/ul": Decimal("0.000001")}),
    # mmol/L deliberately absent: conversion factor is convention-dependent,
    # so hemoglobin in mmol/L is rejected instead of guessed.
    "cbc_hemoglobin": ("g/dL", {"g/dl": Decimal(1), "": Decimal(1), "g/l": Decimal("0.1")}),
}


def canonical_unit_for(test_type: str) -> str | None:
    entry = CANONICAL_UNITS.get(test_type or "")
    return entry[0] if entry else None


def validate_canonical_unit(test_type: str, unit: str) -> None:
    """Raise ValueError if unit is not a known alias for a known test_type."""
    entry = CANONICAL_UNITS.get(test_type or "")
    if entry and _normalize_unit(unit) not in entry[1]:
        raise ValueError(
            f"unsupported unit '{unit}' for {test_type}; expected {entry[0]} or a convertible equivalent"
        )


def _format_decimal(d: Decimal) -> str:
    s = format(d.normalize(), "f")
    return s


def canonicalize_lab_value(test_type: str, value, unit: str) -> tuple[str, str]:
    """Convert (value, unit) to the canonical scale for test_type.

    Preserves censored prefixes ("<70" g/L -> "<7" g/dL) and ND passthrough.
    Raises ValueError for unknown units on known test_types and for
    non-numeric values on known test_types.
    """
    entry = CANONICAL_UNITS.get(test_type or "")
    if entry is None:
        return str(value), str(unit or "")
    canonical, aliases = entry
    factor = aliases.get(_normalize_unit(unit))
    if factor is None:
        raise ValueError(
            f"unsupported unit '{unit}' for {test_type}; expected {canonical} or a convertible equivalent"
        )
    s = str(value).strip()
    if s.upper() in ("ND", "NOT DETECTED", "UNDETECTABLE"):
        return s, canonical
    prefix = ""
    if s[:1] in "<>":
        prefix, s = s[0], s[1:].strip()
    try:
        num = Decimal(s.replace(",", ""))
    except InvalidOperation:
        raise ValueError(f"value must be numeric (got '{value}')") from None
    return f"{prefix}{_format_decimal(num * factor)}", canonical


_TEST_TYPE_ALIASES: dict[str, str] = {
    "bcr_abl1": "bcr_abl1",
    "bcr-abl1": "bcr_abl1",
    "bcr abl1": "bcr_abl1",
    "bcr-abl": "bcr_abl1",
    "bcr/abl1": "bcr_abl1",
    "cbc_wbc": "cbc_wbc",
    "wbc": "cbc_wbc",
    "white blood cells": "cbc_wbc",
    "white_blood_cells": "cbc_wbc",
    "cbc_platelets": "cbc_platelets",
    "platelets": "cbc_platelets",
    "platelet": "cbc_platelets",
    "plt": "cbc_platelets",
    "cbc_hemoglobin": "cbc_hemoglobin",
    "hemoglobin": "cbc_hemoglobin",
    "haemoglobin": "cbc_hemoglobin",
    "hgb": "cbc_hemoglobin",
    "hb": "cbc_hemoglobin",
    "cbc_rbc": "cbc_rbc",
    "rbc": "cbc_rbc",
    "red blood cells": "cbc_rbc",
    "red_blood_cells": "cbc_rbc",
    "basophils": "basophils",
    "basophil": "basophils",
    "eosinophils": "eosinophils",
    "eosinophil": "eosinophils",
    "blast_percentage": "blast_percentage",
    "blast %": "blast_percentage",
    "blast": "blast_percentage",
    "blasts": "blast_percentage",
}


def normalize_test_type(raw: str) -> str:
    """Map display names/aliases to canonical test_type keys, preserving custom labels."""
    s = str(raw or "").strip()
    if not s:
        return ""
    return _TEST_TYPE_ALIASES.get(s.lower(), s)


def parse_lab_date(value) -> datetime | None:
    try:
        return datetime.strptime(str(value).strip(), "%Y-%m-%d")
    except (ValueError, TypeError, AttributeError):
        return None
