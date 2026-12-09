"""Prisreferanse og grovfiltrering (gratis, uten AI)."""
from __future__ import annotations

import re
import statistics
import unicodedata
from dataclasses import dataclass


def norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").lower()
    return re.sub(r"\s+", " ", text)


def has_any(text: str, words: list[str]) -> bool:
    t = norm(text)
    return any(norm(w) in t for w in words)


def reference_price(prices: list[int], min_samples: int) -> tuple[int, int] | None:
    """Robust median: fjerner tilbehør/plassholdere og ekstreme verdier først.

    Returnerer (median, antall) eller None om det er for få datapunkter.
    """
    prices = [p for p in prices if p and p > 0]
    if len(prices) < min_samples:
        return None
    m0 = statistics.median(prices)
    core = [p for p in prices if 0.35 * m0 <= p <= 3 * m0]
    if len(core) < min_samples:
        return None
    return int(statistics.median(core)), len(core)


@dataclass
class Candidate:
    reason: str  # "under_marked", "reparasjon" eller "ai"
    discount: float | None  # 0.3 = 30 % under referanse
    reference: int | None
    samples: int


def classify(price: int | None, title: str, defect: bool, ref: tuple[int, int] | None,
             search_cfg: dict, cfg: dict) -> Candidate | None:
    if price is None or price < cfg.get("min_price", 200):
        return None  # "1 kr", gis bort, pris mangler
    max_price = search_cfg.get("max_price")
    if max_price and price > max_price:
        return None
    if search_cfg.get("mode") == "ai" and cfg.get("ai_enabled", True):
        # Søk der prisene er for ulike til median (f.eks. "defekt", sykler): la AI vurdere alt nytt.
        return Candidate("ai", None, ref[0] if ref else None, ref[1] if ref else 0)
    if not ref:
        return None
    median, n = ref
    discount = 1 - price / median
    if defect and discount >= cfg.get("defect_discount", 0.45):
        return Candidate("reparasjon", discount, median, n)
    if not defect and discount >= search_cfg.get("discount", cfg.get("discount", 0.25)):
        if price < 0.2 * median:
            return None  # mest sannsynlig tilbehør eller feilpris
        return Candidate("under_marked", discount, median, n)
    return None
