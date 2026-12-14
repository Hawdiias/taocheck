# TaoCheck

**Bittensor subnet due-diligence & health checker.** One command answers:
*is this subnet healthy, honest, and safe to stake, mine, or build on?*

```bash
taocheck 64            # full scored report for SN64 (Chutes)
taocheck compare 1 64 44
taocheck scan --limit 20
taocheck 64 --json     # machine-readable, with SHA-256 attestation
```

TaoCheck grades every subnet 0–100 (A–F) across six mechanism-health
dimensions, quoting the raw numbers behind every sub-score. It runs on
free public data only — the [Taoswap API](https://api.taoswap.org), no
API key, no TAO, no stake, no wallet. Python standard library only.

Built for the **2026 Bittensor Global Hackathon, Track 2: Developer
Tools & Infrastructure** ("monitoring and analytics: real-time visibility
into subnet health, emissions, rankings, and consensus anomalies").

## Why

Bittensor's incentive mechanism is only as robust as the subnets running
it. Stake can concentrate until a handful of validators effectively
capture consensus; miner emission can be mostly burned instead of paying
for useful work; pools can be too thin to exit; identities can be blank
while deregistration risk climbs. Today, checking all of that means
clicking through dashboards subnet by subnet. TaoCheck compresses it
into one auditable report — an anti-gaming / mechanism-health lens for
stakers, miners, builders, and subnet operators themselves.

Real example from live data (2026-12-15): SN1 (Apex) looks fine on a
dashboard — big pool, full identity — but TaoCheck flags that **one
validator holds 77.0% of validator stake**. SN138 grades F: no identity,
no active miners, 100% miner burn, 182 TAO pool, one validator at 94.9%.

## Install

Requires Python 3.10+. No dependencies.

```bash
git clone https://github.com/Hawdiias/taocheck.git
cd taocheck
pip install -e .        # provides the `taocheck` command
# …or run without installing:
python3 -m taocheck 64
```

## Usage

```
taocheck <netuid> [--json]           full evidence report for one subnet
taocheck compare <id> <id>... [--json]
taocheck scan [--limit N] [--bottom] [--json]
```

Common options: `--ttl SECONDS` (cache lifetime, default 300),
`--no-cache`, `--cache-dir DIR` (default `~/.cache/taocheck`, or
`$TAOCHECK_CACHE_DIR`).

Responses are cached on disk with a TTL, and 429/503 responses are
retried with backoff (honoring `Retry-After`), so the tool stays well
inside the API's per-IP rate limits and degrades gracefully instead of
dying or inventing numbers.

### Example (live output, 2026-12-15)

```
$ taocheck 64
TaoCheck report: SN64 — Chutes
  Breakthrough Serverless Compute for AI, At Scale.
  Score: 77.9/100  Grade: B  (data coverage 100% of weight)

  [###################-]  97.4  Liquidity & pool depth (weight 25)
      - TAO in pool: 186,481.01 TAO
      - Exit depth to -2% impact: 1,874.23 TAO
      - 24h volume: 488.71 TAO
  [############--------]  58.9  Validator concentration (weight 20)
      - 15 validators with stake; top-1 28.2%, top-5 95.7%, HHI 0.2238
      - Nakamoto coefficient 33
  [##############------]  71.3  Miner activity (weight 15)
      - active miners: 15
      - miner emission burned: 0.0%
      - metagraph: 241 miner UIDs, 15 earning incentive
      - incentive Gini among earning miners: 0.364
  [##########----------]  49.4  Price trend (weight 15)
      - alpha price: 0.056809 TAO
      - price 30d: -7.9%
      - price 7d: -2.1%
  [##################--]  91.4  Deregistration & emission risk (weight 15)
      - deregistration risk: low (prune rank 113)
      - emission share: 6.703% of network
  [####################] 100.0  Identity & transparency (weight 10)
      - identity fields present: name, description, url, github, discord, x_id, image
      - registered 2024-12-21

  Risk flags: none

  Attestation (sha256): 043855781fe75959fe3d76b02120f44b369285bcdeaa8bb83be5f8cc51a0dcfe
```

```
$ taocheck scan --limit 5
TaoCheck scan — top 5 of 138 subnets by health score

   SN  Name                    Score Gr    Liq  Conc  Mine Trend  Risk Ident  Flags
-----------------------------------------------------------------------------------
  120  Affine                   85.2 A      97    72   100    55    90   100  0
   64  Chutes                   84.5 B      97    90    73    49    91   100  0
   50  Synth                    84.4 B      76    89   100    80    80    86  0
   51  lium.io                  82.3 B     100    69    92    39    93   100  0
  114  bitts.io                 82.1 B     73    91    92    60    87   100  0
```

Note: `scan`/`compare` use the list endpoint only (one request for all
subnets), so their concentration sub-score comes from holder-level
HHI/top-10/Nakamoto fields. The single-subnet report additionally
fetches the validator set and metagraph, so its concentration and miner
scores are stricter (SN64: 84.5 in scan vs 77.9 in the full report).
The report is the authoritative grade.

## Scoring methodology

Six dimensions, weights summing to 100. Anchors were calibrated against
the live distribution of all ~138 subnets (2026-12-15 medians: pool
≈5,334 TAO, 24h volume ≈110 TAO, normalized HHI ≈0.071, top-10 share
≈0.61, active miners ≈5). Grades: A ≥85, B ≥70, C ≥55, D ≥40, F <40.

| Dimension | Weight | Inputs (all from Taoswap API) |
|---|---|---|
| Liquidity & pool depth | 25 | TAO in pool (log scale), exit depth to −2% impact, 24h volume |
| Validator concentration | 20 | top-1/top-5 validator stake share, stake HHI, Nakamoto coefficient (holder HHI/top-10 in scan mode) |
| Miner activity | 15 | active miners (log scale), % of miner emission burned, incentive Gini among earning miners |
| Price trend | 15 | alpha price change 30d (60%) and 7d (40%); flat = 55 |
| Deregistration & emission risk | 15 | deregistration risk level + prune rank, share of network emission; emission disabled ⇒ 0 |
| Identity & transparency | 10 | completeness of on-chain identity (name, description, url, github, discord, x_id, image) |

**No fabricated numbers.** If a dimension's data is unavailable (e.g. a
young subnet with no 30d price history), it is marked `n/a`, excluded,
and the remaining weights are renormalized; the report states its data
coverage. Risk flags (thin pool, zero volume, single-validator
dominance >⅓ of stake, miner burn >80%, high/critical deregistration
risk, missing identity/GitHub, parabolic or crashed price, …) are
listed separately so a decent average can't hide a fatal flaw.

**Attestation.** Every JSON report carries the SHA-256 of its canonical
JSON encoding (sorted keys, compact separators, attestation excluded).
Anyone holding the report can recompute the hash and verify it wasn't
altered after generation.

## Tests

Offline, fixture-based (recorded real API responses, trimmed):

```bash
python3 -m unittest discover -s tests -v
```

## Limitations

- **Single data source.** Taoswap's API is free and keyless but has no
  uptime SLA; caching + backoff mitigate, they don't eliminate. A
  chain-RPC verification layer (Subtensor) is on the roadmap.
- **Price trend is absolute, not market-relative.** In a network-wide
  drawdown most subnets score <55 on trend; read it alongside `scan`.
- **Concentration is stake-weighted, not entity-resolved.** One operator
  running many validators/hotkeys looks more diffuse than it is.
- **Snapshot, not history.** Scores describe the moment of generation;
  the attestation pins that moment but trend-of-health needs repeated
  reports (planned: `--watch` history).
- Not financial advice. Verify before staking, mining, or building.

## Roadmap

- Subtensor RPC cross-check of pool/stake figures (second source)
- Historical score tracking + alerts on flag changes
- Owner-history / ownership-transfer signals
- Optional Taostats enrichment (flows, emissions) behind a user key

## License

MIT
