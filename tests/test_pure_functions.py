"""Unit tests for pure functions across the India day-trader skills.

Run from the repo root:  python3 -m pytest tests/  (or plain unittest)
    python3 -m unittest discover tests
No network, no pip installs beyond the standard library.
"""
import importlib.util
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load(folder, filename):
    path = os.path.join(ROOT, folder, filename)
    spec = importlib.util.spec_from_file_location(
        folder.replace("-", "_") + "_" + filename[:-3], path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


scan = load("india-scanner", "scan.py")
size = load("india-budget", "size.py")
exit_plan = load("india-exit", "exit.py")
facts = load("india-analyst", "facts.py")
timemachine = load("india-timemachine", "timemachine.py")


class TestRsi(unittest.TestCase):
    def test_rising_series_is_100(self):
        closes = [100.0 + i for i in range(30)]
        self.assertEqual(scan.rsi14(closes), 100.0)

    def test_falling_series_is_0(self):
        closes = [200.0 - i for i in range(30)]
        self.assertEqual(scan.rsi14(closes), 0.0)

    def test_flat_series_is_50(self):
        self.assertEqual(scan.rsi14([100.0] * 30), 50.0)

    def test_too_short_is_none(self):
        self.assertIsNone(scan.rsi14([100.0, 101.0, 102.0]))

    def test_rsi_in_range(self):
        closes = [100, 102, 101, 103, 99, 98, 101, 104, 103, 105,
                  102, 100, 103, 106, 108, 107, 105, 109, 110, 108]
        value = scan.rsi14([float(c) for c in closes])
        self.assertTrue(0.0 <= value <= 100.0)


class TestCharges(unittest.TestCase):
    def test_known_sample(self):
        # 10 shares, entry 2500, exit 2550, brokerage Rs 20/order.
        # Hand-checked: brokerage 40, STT 0.025% of 25500 = 6.38 (rounded),
        # txn 0.00297% of 50500 = 1.50, SEBI 0.05, stamp 0.75, GST 7.48.
        charges = size.estimate_charges(10, 2500.0, 2550.0)
        self.assertEqual(charges["brokerage"], 40.0)
        self.assertAlmostEqual(charges["stt_sell"], 6.38, places=2)
        self.assertAlmostEqual(charges["total"], 56.15, delta=0.02)

    def test_zero_brokerage(self):
        charges = size.estimate_charges(10, 2500.0, 2550.0,
                                        brokerage_per_order=0.0)
        self.assertEqual(charges["brokerage"], 0.0)
        self.assertLess(charges["total"], 20.0)

    def test_charges_scale_with_qty(self):
        small = size.estimate_charges(10, 1000.0)
        big = size.estimate_charges(100, 1000.0)
        self.assertGreater(big["total"], small["total"])


class TestTickRounding(unittest.TestCase):
    def test_round_down_to_tick(self):
        self.assertAlmostEqual(exit_plan.round_down_tick(1280.07), 1280.05)
        self.assertAlmostEqual(exit_plan.round_down_tick(1280.05), 1280.05)
        self.assertAlmostEqual(exit_plan.round_down_tick(99.99), 99.95)

    def test_round_to_nearest_tick(self):
        self.assertAlmostEqual(exit_plan.round_tick(1280.08), 1280.10)
        self.assertAlmostEqual(exit_plan.round_tick(1280.02), 1280.00)
        self.assertAlmostEqual(exit_plan.round_tick(1280.05), 1280.05)

    def test_symbol_suffix(self):
        self.assertEqual(exit_plan.yahoo_symbol("RELIANCE"), "RELIANCE.NS")
        self.assertEqual(exit_plan.yahoo_symbol("RELIANCE.BO"), "RELIANCE.BO")
        self.assertEqual(scan.yahoo_symbol("SBIN"), "SBIN.NS")

    def test_rounding_note(self):
        self.assertEqual(exit_plan.rounding_note("entry", 31.12, 31.10),
                         "note: entry 31.12 rounded to tick 31.10")
        self.assertIsNone(exit_plan.rounding_note("entry", 31.10, 31.10))


class TestDeliveryCharges(unittest.TestCase):
    def test_delivery_stt_both_sides(self):
        charges = size.estimate_charges(169, 73.95, 73.95, delivery=True)
        # STT 0.1% of ~Rs 12,498 each side.
        self.assertAlmostEqual(charges["stt_buy"], 12.50, delta=0.02)
        self.assertAlmostEqual(charges["stt_sell"], 12.50, delta=0.02)
        intraday = size.estimate_charges(169, 73.95, 73.95)
        self.assertEqual(intraday["stt_buy"], 0.0)
        self.assertGreater(charges["total"], intraday["total"])


class TestStalenessWarnings(unittest.TestCase):
    def q(self, period_end, net=100.0):
        return {"period_end": period_end, "net_income_inr": net}

    def test_stale_quarters_warn(self):
        quarters = [self.q("2021-06-30", None), self.q("2019-06-30")]
        warnings = facts.staleness_warnings(quarters, "2026-12-13")
        self.assertTrue(any("STALE" in w for w in warnings))
        self.assertTrue(any("MISSING" in w for w in warnings))
        self.assertTrue(any("n/a" in w for w in warnings))

    def test_fresh_quarters_quiet(self):
        quarters = [self.q("2026-09-30"), self.q("2026-06-30"),
                    self.q("2026-03-31"), self.q("2025-12-31")]
        self.assertEqual(facts.staleness_warnings(quarters, "2026-12-13"), [])

    def test_missing_quarter_warns(self):
        quarters = [self.q("2026-09-30"), self.q("2026-03-31")]
        warnings = facts.staleness_warnings(quarters, "2026-12-13")
        self.assertTrue(any("MISSING" in w for w in warnings))
        self.assertFalse(any("STALE" in w for w in warnings))


class TestVerdictText(unittest.TestCase):
    def test_neither_dominant_framing(self):
        text = timemachine.verdict_text(0.0, 4.0, 96.0, 2.0)
        self.assertIn("most replays resolve neither way", text)
        self.assertNotIn("strongly toward stop", text)
        self.assertIn("96.0%", text)

    def test_resolved_led_keeps_label_and_math(self):
        text = timemachine.verdict_text(10.0, 40.0, 50.0, 2.0)
        self.assertIn("toward stop", text)
        self.assertIn("neither 50.0%", text)


if __name__ == "__main__":
    unittest.main()
