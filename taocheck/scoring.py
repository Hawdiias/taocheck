"""Scoring engine: turn real Taoswap fields into a 0-100 health score.

Rules of the house:
- Only real, observed fields are scored. If a dimension's data is missing,
  the dimension is marked unavailable and the remaining weights are
  renormalized. Nothing is imputed or fabricated.
- Every dimension carries human-readable evidence lines quoting the raw
  numbers, so a reader can audit the score without trusting us.
- Anchors below were calibrated against the live distribution of all
  ~138 subnets on 2026-12-15 (medians: pool ~5,334 TAO, 24h volume
  ~110 TAO, normalized HHI ~0.071, top-10 share ~0.61, active miners ~5).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

# Dimension weights (sum 100). Concentration + liquidity dominate because
# they map directly to mechanism robustness: can stake enter/exit, and can
# a small cartel capture consensus?
WEIGHTS = {
    "liquidity": 25,
    "concentration": 20,
    "miner_activity": 15,
    "price_trend": 15,
    "risk": 15,
    "identity": 10,
}

LABELS = {
    "liquidity": "Liquidity & pool depth",
    "concentration": "Validator concentration",
    "miner_activity": "Miner activity",
    "price_trend": "Price trend",
    "risk": "Deregistration & emission risk",
    "identity": "Identity & transparency",
}


@dataclass
class Dimension:
    key: str
    score: float | None  # None = unavailable
    evidence: list[str] = field(default_factory=list)

    @property
    def available(self) -> bool:
        return self.score is not None


def _num(value):
    """Return float(value) for real numbers, else None (bools excluded)."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)) and math.isfinite(value):
        return float(value)
    return None


def _clamp(x: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, x))


def _fmt(x: float, digits: int = 2) -> str:
    return f"{x:,.{digits}f}"


def _weighted(parts: list[tuple[float | None, float]]) -> float | None:
    """Weighted mean over available (score, weight) parts; None if none."""
    avail = [(s, w) for s, w in parts if s is not None]
    if not avail:
        return None
    return sum(s * w for s, w in avail) / sum(w for _, w in avail)


# ----------------------------------------------------------------------
# Dimension scorers. Each takes the subnet dict (list or detail shape —
# detail is a superset) plus optional validator rows.
# ----------------------------------------------------------------------

def score_liquidity(subnet: dict) -> Dimension:
    ev: list[str] = []
    pool = _num(subnet.get("root_in_pool"))
    depth = _num(subnet.get("depth_down_2pct"))
    volume = _num(subnet.get("volume_24h"))

    pool_score = None
    if pool is not None and pool > 0:
        # log scale: 100 TAO -> 0, 1,000 -> 33, 10,000 -> 67, 100,000+ -> 100
        pool_score = _clamp((math.log10(pool) - 2.0) / 3.0 * 100.0)
        ev.append(f"TAO in pool: {_fmt(pool)} TAO")
    depth_score = None
    if depth is not None and depth > 0:
        # TAO that can exit before -2% price impact: 3 -> 0, 100 -> 61, 1,000+ -> 100
        depth_score = _clamp((math.log10(depth) - 0.5) / 2.5 * 100.0)
        ev.append(f"Exit depth to -2% impact: {_fmt(depth)} TAO")
    volume_score = None
    if volume is not None:
        # 0 -> 0, 10 -> 35, 100 -> 67, 1,000+ -> 100
        volume_score = _clamp(math.log10(volume + 1.0) / 3.0 * 100.0)
        ev.append(f"24h volume: {_fmt(volume)} TAO")

    score = _weighted([(pool_score, 0.5), (depth_score, 0.25), (volume_score, 0.25)])
    if score is None:
        ev.append("no pool/depth/volume data reported")
    return Dimension("liquidity", score, ev)


def score_concentration(subnet: dict, validators: list[dict] | None) -> Dimension:
    ev: list[str] = []
    parts: list[tuple[float | None, float]] = []

    stakes = []
    if validators:
        stakes = sorted(
            (s for s in (_num(v.get("stake")) for v in validators) if s and s > 0),
            reverse=True,
        )
    if stakes:
        total = sum(stakes)
        shares = [s / total for s in stakes]
        top1, top5 = shares[0], sum(shares[:5])
        hhi = sum(s * s for s in shares)
        # top-1: 5% -> 100, 60% -> 0
        parts.append((_clamp(100.0 - (top1 - 0.05) / 0.55 * 100.0), 0.4))
        # HHI: validator sets are small (<=64), so HHI runs naturally high;
        # 0.03 (diffuse) -> 100, 0.35 (captured) -> 0
        parts.append((_clamp(100.0 - (hhi - 0.03) / 0.32 * 100.0), 0.4))
        ev.append(
            f"{len(stakes)} validators with stake; top-1 {top1 * 100:.1f}%, "
            f"top-5 {top5 * 100:.1f}%, HHI {hhi:.4f}"
        )
    elif subnet.get("concentration_measured"):
        hhi_n = _num(subnet.get("hhi_normalized"))
        top10 = _num(subnet.get("top10_share"))
        if hhi_n is not None:
            parts.append((_clamp(100.0 - hhi_n / 0.25 * 100.0), 0.5))
            ev.append(f"normalized HHI {hhi_n:.4f} (Taoswap holder concentration)")
        if top10 is not None:
            # top-10 share: 20% -> 100, 100% -> 0
            parts.append((_clamp(100.0 - (top10 - 0.20) / 0.80 * 100.0), 0.5))
            ev.append(f"top-10 holder share {top10 * 100:.1f}%")
    else:
        ev.append("concentration not measured for this subnet")

    nakamoto = _num(subnet.get("nakamoto_coefficient"))
    if nakamoto is not None and nakamoto > 0:
        # 1 -> 0, 4 -> 40, 16 -> 80, 32+ -> 100
        parts.append((_clamp(math.log2(nakamoto) / 5.0 * 100.0), 0.2))
        ev.append(f"Nakamoto coefficient {int(nakamoto)}")

    return Dimension("concentration", _weighted(parts), ev)


def gini(values: list[float]) -> float | None:
    """Gini coefficient of a non-negative distribution; None if undefined."""
    vals = sorted(v for v in values if v is not None and v >= 0)
    n = len(vals)
    if n == 0 or sum(vals) <= 0:
        return None
    cumulative = sum((i + 1) * v for i, v in enumerate(vals))
    return (2.0 * cumulative) / (n * sum(vals)) - (n + 1.0) / n


def score_miner_activity(subnet: dict) -> Dimension:
    ev: list[str] = []
    parts: list[tuple[float | None, float]] = []

    active = _num(subnet.get("active_miners"))
    if active is not None:
        # log2 scale: 0 -> 0, 1 -> 14, 7 -> 43, 31 -> 71, 127+ -> 100
        parts.append((_clamp(math.log2(active + 1.0) / 7.0 * 100.0), 0.5))
        ev.append(f"active miners: {int(active)}")

    burn = _num(subnet.get("emission_miner_burn"))
    if burn is not None:
        # % of miner emission burned instead of paid out: mechanism is
        # either filtering hard or failing to reward useful work.
        parts.append((_clamp(100.0 - burn), 0.3))
        ev.append(f"miner emission burned: {burn:.1f}%")

    neurons = subnet.get("neurons")
    if isinstance(neurons, list) and neurons:
        miners = [n for n in neurons if isinstance(n, dict) and n.get("type") == "miner"]
        incentives = [_num(n.get("incentive")) or 0.0 for n in miners]
        earning = sum(1 for v in incentives if v > 0)
        g = gini([v for v in incentives if v > 0])
        if miners:
            ev.append(
                f"metagraph: {len(miners)} miner UIDs, {earning} earning incentive"
            )
        if g is not None:
            # incentive Gini among earners: 0 -> 100, 0.9 -> 10
            parts.append((_clamp(100.0 - g * 100.0), 0.2))
            ev.append(f"incentive Gini among earning miners: {g:.3f}")

    score = _weighted(parts)
    if score is None:
        ev.append("no miner activity data reported")
    return Dimension("miner_activity", score, ev)


def score_price_trend(subnet: dict) -> Dimension:
    ev: list[str] = []
    parts: list[tuple[float | None, float]] = []
    price = _num(subnet.get("price"))
    if price is not None:
        ev.append(f"alpha price: {price:.6f} TAO")
    for key, label, weight in (
        ("price_evolution_d_30", "30d", 0.6),
        ("price_evolution_d_7", "7d", 0.4),
    ):
        pct = _num(subnet.get(key))
        if pct is not None:
            # flat -> 55, +45% -> 100, -55% -> 0. Absolute, not vs market:
            # in a market-wide drawdown most subnets score below 55 here.
            parts.append((_clamp(55.0 + pct), weight))
            ev.append(f"price {label}: {pct:+.1f}%")
    score = _weighted(parts)
    if score is None:
        ev.append("no price history reported (young subnet?)")
    return Dimension("price_trend", score, ev)


_RISK_SCORES = {"immune": 100.0, "low": 90.0, "medium": 55.0, "high": 25.0, "critical": 0.0}


def score_risk(subnet: dict) -> Dimension:
    ev: list[str] = []
    parts: list[tuple[float | None, float]] = []

    dereg = subnet.get("dereg")
    if isinstance(dereg, dict) and dereg.get("risk_level") in _RISK_SCORES:
        level = dereg["risk_level"]
        parts.append((_RISK_SCORES[level], 0.7))
        line = f"deregistration risk: {level}"
        rank = dereg.get("prune_rank")
        if rank is not None:
            line += f" (prune rank {rank})"
        if dereg.get("is_immune") and dereg.get("immunity_ends_at"):
            line += f", immune until {dereg['immunity_ends_at'][:10]}"
        ev.append(line)

    emission_pct = _num(subnet.get("emission_percent"))
    if emission_pct is not None:
        # share of network emission: 0.01% -> 10, 0.1% -> 40, 1% -> 70, 6.7% -> 95
        parts.append((_clamp(70.0 + 30.0 * math.log10(max(emission_pct, 1e-4))), 0.3))
        ev.append(f"emission share: {emission_pct:.3f}% of network")

    if subnet.get("emission_is_enabled") is False:
        ev.append("emission is DISABLED for this subnet")
        return Dimension("risk", 0.0, ev)

    score = _weighted(parts)
    if score is None:
        ev.append("no deregistration/emission data reported")
    return Dimension("risk", score, ev)


_IDENTITY_FIELDS = ("name", "description", "url", "github", "discord", "x_id", "image")


def score_identity(subnet: dict) -> Dimension:
    identity = subnet.get("identity")
    if not isinstance(identity, dict) or not identity:
        return Dimension("identity", 0.0, ["no on-chain identity registered"])
    present = [f for f in _IDENTITY_FIELDS if identity.get(f)]
    missing = [f for f in _IDENTITY_FIELDS if not identity.get(f)]
    score = len(present) / len(_IDENTITY_FIELDS) * 100.0
    ev = [f"identity fields present: {', '.join(present) or 'none'}"]
    if missing:
        ev.append(f"identity fields missing: {', '.join(missing)}")
    registered = subnet.get("registered_at")
    if registered:
        ev.append(f"registered {str(registered)[:10]}")
    return Dimension("identity", score, ev)


# ----------------------------------------------------------------------
# Risk flags: plain-language warnings derived from the same real fields.
# ----------------------------------------------------------------------

def risk_flags(subnet: dict, validators: list[dict] | None) -> list[str]:
    flags: list[str] = []
    dereg = subnet.get("dereg") or {}
    if dereg.get("risk_level") in ("high", "critical"):
        flags.append(
            f"DEREGISTRATION RISK {dereg['risk_level'].upper()}"
            + (f" (prune rank {dereg['prune_rank']})" if dereg.get("prune_rank") is not None else "")
        )
    if subnet.get("emission_is_enabled") is False:
        flags.append("EMISSION DISABLED")
    pool = _num(subnet.get("root_in_pool"))
    if pool is not None and pool < 500:
        flags.append(f"THIN POOL: only {_fmt(pool)} TAO — exits will slip hard")
    volume = _num(subnet.get("volume_24h"))
    if volume is not None and volume == 0:
        flags.append("ZERO 24h VOLUME")
    active = _num(subnet.get("active_miners"))
    if active is not None and active == 0:
        flags.append("NO ACTIVE MINERS")
    burn = _num(subnet.get("emission_miner_burn"))
    if burn is not None and burn > 80:
        flags.append(f"MINER BURN {burn:.0f}%: most miner emission is burned, not paid")
    hhi_n = _num(subnet.get("hhi_normalized"))
    if hhi_n is not None and hhi_n > 0.15:
        flags.append(f"HIGH CONCENTRATION: normalized HHI {hhi_n:.3f}")
    nakamoto = _num(subnet.get("nakamoto_coefficient"))
    if nakamoto is not None and 0 < nakamoto <= 2:
        flags.append(f"NAKAMOTO COEFFICIENT {int(nakamoto)}: 1-2 entities control majority stake")
    if validators:
        stakes = sorted(
            (s for s in (_num(v.get("stake")) for v in validators) if s and s > 0),
            reverse=True,
        )
        if stakes and stakes[0] / sum(stakes) > 1.0 / 3.0:
            flags.append(
                f"SINGLE-VALIDATOR DOMINANCE: top validator holds "
                f"{stakes[0] / sum(stakes) * 100:.1f}% of validator stake"
            )
    identity = subnet.get("identity")
    if not isinstance(identity, dict) or not identity:
        flags.append("NO ON-CHAIN IDENTITY")
    else:
        if not identity.get("github"):
            flags.append("NO GITHUB LINKED IN IDENTITY")
        if not identity.get("description"):
            flags.append("NO DESCRIPTION IN IDENTITY")
    d30 = _num(subnet.get("price_evolution_d_30"))
    if d30 is not None and d30 < -50:
        flags.append(f"PRICE -{abs(d30):.0f}% IN 30D")
    if d30 is not None and d30 > 100:
        flags.append(f"PRICE +{d30:.0f}% IN 30D (parabolic — check what changed)")
    holders = _num(subnet.get("holders_count"))
    if holders is not None and holders < 100:
        flags.append(f"FEW HOLDERS: {int(holders)}")
    return flags


# ----------------------------------------------------------------------
# Whole-subnet scoring
# ----------------------------------------------------------------------

def grade_for(score: float) -> str:
    if score >= 85:
        return "A"
    if score >= 70:
        return "B"
    if score >= 55:
        return "C"
    if score >= 40:
        return "D"
    return "F"


def score_subnet(subnet: dict, validators: list[dict] | None = None) -> dict:
    """Score one subnet dict. Returns dimensions + renormalized total."""
    dims = [
        score_liquidity(subnet),
        score_concentration(subnet, validators),
        score_miner_activity(subnet),
        score_price_trend(subnet),
        score_risk(subnet),
        score_identity(subnet),
    ]
    avail_weight = sum(WEIGHTS[d.key] for d in dims if d.available)
    total = None
    if avail_weight:
        total = sum(d.score * WEIGHTS[d.key] for d in dims if d.available) / avail_weight
    return {
        "dimensions": {
            d.key: {
                "label": LABELS[d.key],
                "weight": WEIGHTS[d.key],
                "score": round(d.score, 1) if d.score is not None else None,
                "available": d.available,
                "evidence": d.evidence,
            }
            for d in dims
        },
        "score": round(total, 1) if total is not None else None,
        "grade": grade_for(total) if total is not None else None,
        "weight_coverage_pct": round(avail_weight, 1),
        "flags": risk_flags(subnet, validators),
    }
