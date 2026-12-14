"""TaoCheck CLI.

  taocheck <netuid>              full scored report for one subnet
  taocheck compare <id> <id>...  side-by-side dimension table
  taocheck scan [--limit N]      rank all subnets by health score

Add --json to any command for machine-readable output (includes the
SHA-256 attestation for single-subnet reports).
"""

from __future__ import annotations

import argparse
import json
import sys

from . import __version__
from .client import DEFAULT_TTL_SECONDS, TaoCheckError, TaoswapClient
from .report import build_report, build_scan_row, render_compare, render_report, render_scan


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="emit JSON instead of text")
    parser.add_argument(
        "--ttl",
        type=int,
        default=DEFAULT_TTL_SECONDS,
        help=f"cache TTL in seconds (default {DEFAULT_TTL_SECONDS})",
    )
    parser.add_argument("--no-cache", action="store_true", help="bypass the on-disk cache")
    parser.add_argument(
        "--cache-dir", default=None, help="cache directory (default ~/.cache/taocheck)"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="taocheck",
        description="Bittensor subnet due-diligence & health checker (Taoswap API, no key needed).",
    )
    parser.add_argument("--version", action="version", version=f"taocheck {__version__}")
    sub = parser.add_subparsers(dest="command")

    p_report = sub.add_parser("report", help="full report for one subnet (default command)")
    p_report.add_argument("netuid", type=int)
    _add_common(p_report)

    p_compare = sub.add_parser("compare", help="compare two or more subnets")
    p_compare.add_argument("netuids", type=int, nargs="+")
    _add_common(p_compare)

    p_scan = sub.add_parser("scan", help="rank all subnets by health score")
    p_scan.add_argument("--limit", type=int, default=20, help="rows to show (default 20)")
    p_scan.add_argument(
        "--bottom", action="store_true", help="show the lowest-scoring subnets instead"
    )
    _add_common(p_scan)
    return parser


def _client(args) -> TaoswapClient:
    from pathlib import Path

    return TaoswapClient(
        cache_dir=Path(args.cache_dir) if getattr(args, "cache_dir", None) else None,
        ttl_seconds=args.ttl,
        use_cache=not args.no_cache,
    )


def _emit_json(obj) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def cmd_report(args, client: TaoswapClient) -> int:
    if args.netuid == 0:
        print(
            "SN0 is the root subnet — it has no alpha pool, miners, or identity "
            "to grade. Try a netuid >= 1 (see `taocheck scan`).",
            file=sys.stderr,
        )
        return 2
    subnet = client.get_subnet(args.netuid)
    validators = None
    try:
        payload = client.get_validators(args.netuid)
        validators = payload.get("results") if isinstance(payload, dict) else None
    except TaoCheckError as exc:
        # Degrade, don't die: concentration falls back to list-level fields.
        print(f"warning: validator data unavailable ({exc})", file=sys.stderr)
    report = build_report(subnet, validators)
    if args.json:
        _emit_json(report)
    else:
        print(render_report(report))
    return 0


def _rows_for(client: TaoswapClient, netuids: list[int] | None) -> tuple[list[dict], int]:
    payload = client.list_subnets()
    subnets = payload.get("results", []) if isinstance(payload, dict) else []
    subnets = [s for s in subnets if isinstance(s, dict) and s.get("id")]
    total = len(subnets)
    if netuids is not None:
        by_id = {s["id"]: s for s in subnets}
        missing = [n for n in netuids if n not in by_id]
        if missing:
            raise TaoCheckError(
                f"netuid(s) not found: {', '.join(str(m) for m in missing)}"
            )
        subnets = [by_id[n] for n in netuids]
    return [build_scan_row(s) for s in subnets], total


def cmd_compare(args, client: TaoswapClient) -> int:
    rows, _ = _rows_for(client, args.netuids)
    if args.json:
        _emit_json({"tool": "taocheck", "version": __version__, "compare": rows})
    else:
        print(render_compare(rows))
    return 0


def cmd_scan(args, client: TaoswapClient) -> int:
    rows, total = _rows_for(client, None)
    scored = [r for r in rows if r["score"] is not None]
    scored.sort(key=lambda r: r["score"], reverse=not args.bottom)
    shown = scored[: max(args.limit, 0)]
    if args.json:
        _emit_json(
            {
                "tool": "taocheck",
                "version": __version__,
                "total_subnets": total,
                "shown": len(shown),
                "scan": shown,
            }
        )
    else:
        print(render_scan(shown, total, bottom=args.bottom))
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # Bare `taocheck 64` means `taocheck report 64`.
    if argv and argv[0].lstrip("-").isdigit():
        argv = ["report"] + argv
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 2
    client = _client(args)
    try:
        if args.command == "report":
            return cmd_report(args, client)
        if args.command == "compare":
            return cmd_compare(args, client)
        if args.command == "scan":
            return cmd_scan(args, client)
    except TaoCheckError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
