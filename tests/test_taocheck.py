"""Offline tests: recorded Taoswap fixtures + fake HTTP opener. No network."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from taocheck.client import NotFoundError, RateLimitError, TaoswapClient
from taocheck.report import attest, build_report, build_scan_row, canonical_json
from taocheck.scoring import WEIGHTS, gini, grade_for, score_subnet

FIXTURES = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class ScoringTests(unittest.TestCase):
    def setUp(self):
        self.listing = {s["id"]: s for s in load("subnets_list.json")["results"]}
        self.detail64 = load("subnet_64.json")
        self.validators64 = load("validators_64.json")["results"]

    def test_weights_sum_100(self):
        self.assertEqual(sum(WEIGHTS.values()), 100)

    def test_healthy_subnet_scores_high(self):
        result = score_subnet(self.detail64, self.validators64)
        self.assertGreater(result["score"], 65)
        self.assertIn(result["grade"], ("A", "B"))
        self.assertEqual(result["weight_coverage_pct"], 100)
        self.assertEqual(result["flags"], [])

    def test_dead_subnet_scores_low_with_flags(self):
        result = score_subnet(self.listing[138])
        self.assertLess(result["score"], 40)
        self.assertEqual(result["grade"], "F")
        joined = " ".join(result["flags"])
        self.assertIn("NO ACTIVE MINERS", joined)
        self.assertIn("NO ON-CHAIN IDENTITY", joined)

    def test_unavailable_dimension_renormalizes(self):
        subnet = dict(self.listing[64])
        subnet["price_evolution_d_7"] = None
        subnet["price_evolution_d_30"] = None
        result = score_subnet(subnet)
        self.assertFalse(result["dimensions"]["price_trend"]["available"])
        self.assertIsNone(result["dimensions"]["price_trend"]["score"])
        self.assertEqual(result["weight_coverage_pct"], 85)
        self.assertIsNotNone(result["score"])

    def test_empty_subnet_never_fabricates(self):
        result = score_subnet({"id": 999})
        # identity is the only dimension we can honestly score (absent = 0)
        self.assertEqual(result["dimensions"]["identity"]["score"], 0.0)
        for key in ("liquidity", "concentration", "miner_activity", "price_trend", "risk"):
            self.assertIsNone(result["dimensions"][key]["score"], key)

    def test_single_validator_dominance_flag(self):
        validators = [{"stake": 900.0}, {"stake": 100.0}]
        result = score_subnet(self.listing[64], validators)
        self.assertTrue(any("SINGLE-VALIDATOR" in f for f in result["flags"]))
        self.assertLess(result["dimensions"]["concentration"]["score"], 40)

    def test_emission_disabled_zeroes_risk(self):
        subnet = dict(self.listing[64], emission_is_enabled=False)
        result = score_subnet(subnet)
        self.assertEqual(result["dimensions"]["risk"]["score"], 0.0)
        self.assertIn("EMISSION DISABLED", result["flags"])

    def test_grade_boundaries(self):
        self.assertEqual(grade_for(85), "A")
        self.assertEqual(grade_for(84.9), "B")
        self.assertEqual(grade_for(70), "B")
        self.assertEqual(grade_for(55), "C")
        self.assertEqual(grade_for(40), "D")
        self.assertEqual(grade_for(39.9), "F")

    def test_gini(self):
        self.assertAlmostEqual(gini([1, 1, 1, 1]), 0.0)
        self.assertGreater(gini([0, 0, 0, 10]), 0.7)
        self.assertIsNone(gini([]))
        self.assertIsNone(gini([0, 0]))

    def test_scan_row_shape(self):
        row = build_scan_row(self.listing[44])
        self.assertEqual(row["netuid"], 44)
        self.assertEqual(row["name"], "Score")
        self.assertIsNotNone(row["score"])


class ReportTests(unittest.TestCase):
    def test_attestation_verifies_and_detects_tampering(self):
        detail = load("subnet_64.json")
        validators = load("validators_64.json")["results"]
        report = build_report(detail, validators)
        self.assertEqual(report["attestation"]["hash"], attest(report))
        tampered = json.loads(canonical_json(report))
        tampered["score"] = 100.0
        self.assertNotEqual(tampered["attestation"]["hash"], attest(tampered))

    def test_report_is_json_serializable(self):
        report = build_report(load("subnet_64.json"), load("validators_64.json")["results"])
        json.dumps(report)  # must not raise


class ClientTests(unittest.TestCase):
    def make_client(self, opener, **kwargs):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return TaoswapClient(
            cache_dir=Path(tmp.name), opener=opener, sleep=lambda s: None, **kwargs
        )

    def test_cache_hit_avoids_second_fetch(self):
        calls = []

        def opener(url, headers):
            calls.append(url)
            return 200, {}, b'{"results": []}'

        client = self.make_client(opener)
        client.list_subnets()
        client.list_subnets()
        self.assertEqual(len(calls), 1)

    def test_cache_expiry_refetches(self):
        calls = []
        clock = {"t": 1000.0}

        def opener(url, headers):
            calls.append(url)
            return 200, {}, b'{"results": []}'

        client = self.make_client(opener, ttl_seconds=60, now=lambda: clock["t"])
        client.list_subnets()
        clock["t"] += 61
        client.list_subnets()
        self.assertEqual(len(calls), 2)

    def test_404_raises_not_found(self):
        client = self.make_client(lambda url, h: (404, {}, b'{"error": true}'))
        with self.assertRaises(NotFoundError):
            client.get_subnet(9999)

    def test_429_retries_then_raises_rate_limit(self):
        calls = []

        def opener(url, headers):
            calls.append(url)
            return 429, {"retry-after": "0"}, b"slow down"

        client = self.make_client(opener, max_retries=2)
        with self.assertRaises(RateLimitError):
            client.list_subnets()
        self.assertEqual(len(calls), 3)  # initial + 2 retries

    def test_503_then_success(self):
        responses = [(503, {}, b""), (200, {}, b'{"results": [1]}')]
        client = self.make_client(lambda url, h: responses.pop(0))
        self.assertEqual(client.list_subnets(), {"results": [1]})


if __name__ == "__main__":
    unittest.main()
