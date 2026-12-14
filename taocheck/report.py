"""Report assembly, SHA-256 attestation, and terminal rendering.

The attestation is the SHA-256 of the canonical JSON encoding of the
report (sorted keys, compact separators, attestation field excluded).
Anyone with the same report JSON can recompute it and verify the report
was not altered after generation — the same pattern as OrbitCheck.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from . import __version__
from .scoring import score_subnet

DISCLAIMER = (
    "TaoCheck is a due-diligence aid, not financial advice. Scores are "
    "computed from public Taoswap API data at generation time; verify "
    "before staking, mining, or building on a subnet."
)


def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def attest(report: dict) -> str:
    body = {k: v for k, v in report.items() if k != "attestation"}
    return hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()


def _identity_summary(subnet: dict) -> dict:
    identity = subnet.get("identity") or {}
    return {
        "name": subnet.get("name") or identity.get("name"),
        "description": identity.get("description"),
        "url": identity.get("url"),
        "github": identity.get("github"),
        "discord": identity.get("discord"),
        "x_id": identity.get("x_id"),
        "owner": subnet.get("owner"),
        "registered_at": subnet.get("registered_at"),
    }


def build_report(subnet: dict, validators: list[dict] | None = None) -> dict:
    scored = score_subnet(subnet, validators)
    report = {
        "tool": "taocheck",
        "version": __version__,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": "https://api.taoswap.org",
        "netuid": subnet.get("id"),
        "identity": _identity_summary(subnet),
        "score": scored["score"],
        "grade": scored["grade"],
        "weight_coverage_pct": scored["weight_coverage_pct"],
        "dimensions": scored["dimensions"],
        "flags": scored["flags"],
        "disclaimer": DISCLAIMER,
    }
    report["attestation"] = {"algorithm": "sha256", "hash": attest(report)}
    return report


def build_scan_row(subnet: dict) -> dict:
    """Lightweight row for `scan`/`compare` (list-endpoint data only)."""
    scored = score_subnet(subnet, validators=None)
    identity = subnet.get("identity") or {}
    return {
        "netuid": subnet.get("id"),
        "name": subnet.get("name") or identity.get("name"),
        "score": scored["score"],
        "grade": scored["grade"],
        "weight_coverage_pct": scored["weight_coverage_pct"],
        "dimensions": {
            key: dim["score"] for key, dim in scored["dimensions"].items()
        },
        "flags": scored["flags"],
    }


# ----------------------------------------------------------------------
# Terminal rendering
# ----------------------------------------------------------------------

def _bar(score: float | None, width: int = 20) -> str:
    if score is None:
        return "?" * width
    filled = round(score / 100.0 * width)
    return "#" * filled + "-" * (width - filled)


def render_report(report: dict) -> str:
    ident = report["identity"]
    lines = []
    title = f"SN{report['netuid']}"
    if ident.get("name"):
        title += f" — {ident['name']}"
    lines.append(f"TaoCheck report: {title}")
    if ident.get("description"):
        lines.append(f"  {ident['description']}")
    score = report["score"]
    if score is None:
        lines.append("  Score: unavailable (no scorable data returned)")
    else:
        lines.append(
            f"  Score: {score:.1f}/100  Grade: {report['grade']}"
            f"  (data coverage {report['weight_coverage_pct']:.0f}% of weight)"
        )
    lines.append("")
    for dim in report["dimensions"].values():
        s = dim["score"]
        score_txt = f"{s:5.1f}" if s is not None else "  n/a"
        lines.append(
            f"  [{_bar(s)}] {score_txt}  {dim['label']} (weight {dim['weight']})"
        )
        for ev in dim["evidence"]:
            lines.append(f"      - {ev}")
    lines.append("")
    if report["flags"]:
        lines.append("  Risk flags:")
        for flag in report["flags"]:
            lines.append(f"    ! {flag}")
    else:
        lines.append("  Risk flags: none")
    lines.append("")
    lines.append(f"  Attestation (sha256): {report['attestation']['hash']}")
    lines.append(f"  Generated {report['generated_at']} from {report['source']}")
    lines.append(f"  {report['disclaimer']}")
    return "\n".join(lines)


def render_compare(rows: list[dict]) -> str:
    header = f"{'SN':>5}  {'Name':<22} {'Score':>6} {'Gr':<3} {'Liq':>5} {'Conc':>5} {'Mine':>5} {'Trend':>5} {'Risk':>5} {'Ident':>5}  Flags"
    lines = [header, "-" * len(header)]
    for row in rows:
        d = row["dimensions"]

        def cell(key):
            v = d.get(key)
            return f"{v:5.0f}" if v is not None else "  n/a"

        score = f"{row['score']:6.1f}" if row["score"] is not None else "   n/a"
        lines.append(
            f"{row['netuid']:>5}  {(row['name'] or '?')[:22]:<22} {score} "
            f"{row['grade'] or '-':<3} {cell('liquidity')} {cell('concentration')} "
            f"{cell('miner_activity')} {cell('price_trend')} {cell('risk')} "
            f"{cell('identity')}  {len(row['flags'])}"
        )
    return "\n".join(lines)


def render_scan(rows: list[dict], total: int, bottom: bool = False) -> str:
    which = "bottom" if bottom else "top"
    lines = [f"TaoCheck scan — {which} {len(rows)} of {total} subnets by health score", ""]
    lines.append(render_compare(rows))
    lines.append("")
    lines.append(
        "Scan uses list-endpoint data only (no per-subnet validator/metagraph "
        "fetch). Run `taocheck <netuid>` for the full evidence report."
    )
    return "\n".join(lines)
