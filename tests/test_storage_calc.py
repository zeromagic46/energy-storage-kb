#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for scripts/storage_calc.py."""

import io
import math
import unittest
from contextlib import redirect_stdout

from scripts import storage_calc as sc


class TestStorageCalc(unittest.TestCase):
    def test_investment_budget_defaults(self):
        res = sc.investment_budget(power_mw=100, duration_h=4, unit_cost=0.85)
        self.assertEqual(res["energy_mwh"], 400.0)
        self.assertAlmostEqual(res["total_capex_wan"], 34000.0, places=6)
        breakdown_sum = sum(res["breakdown_wan"].values())
        self.assertAlmostEqual(breakdown_sum, res["total_capex_wan"], places=6)
        self.assertAlmostEqual(res["breakdown_wan"]["battery"], 34000.0 * 0.65, places=6)

    def test_yearly_discharge_decay(self):
        y1 = sc.yearly_discharge(400, 330, 0.95, 0.02, math.sqrt(0.90), 1)
        y2 = sc.yearly_discharge(400, 330, 0.95, 0.02, math.sqrt(0.90), 2)
        self.assertAlmostEqual(y2 / y1, 0.98, places=6)

    def test_lcos_positive_and_monotonic(self):
        base = sc.lcos(energy_mwh=400, capex_wan=34000)
        higher_capex = sc.lcos(energy_mwh=400, capex_wan=40000)
        higher_wacc = sc.lcos(energy_mwh=400, capex_wan=34000, wacc=0.10)
        self.assertGreater(base["lcos_yuan_per_kwh"], 0)
        self.assertGreater(higher_capex["lcos_yuan_per_kwh"], base["lcos_yuan_per_kwh"])
        self.assertGreater(higher_wacc["lcos_yuan_per_kwh"], base["lcos_yuan_per_kwh"])

    def test_lcos_zero_energy_returns_inf(self):
        res = sc.lcos(energy_mwh=0, capex_wan=1000)
        self.assertTrue(math.isinf(res["lcos_yuan_per_kwh"]))

    def test_peak_valley_arbitrage(self):
        res = sc.peak_valley_arbitrage(
            energy_mwh=400, cycles=330, rte=0.90,
            peak_price=0.45, valley_price=0.25, strategy_factor=1.0,
        )
        self.assertAlmostEqual(res["spread_yuan_per_kwh"], 0.20, places=6)
        # 400 * 330 * 0.90 * 0.20 * 1000 / 10000 = 2376.0 万元
        self.assertAlmostEqual(res["annual_revenue_wan"], 2376.0, places=6)

    def test_capacity_compensation(self):
        res = sc.capacity_compensation(energy_mwh=400, cycles=330, dod=0.95, comp_rate=0.28)
        # 400 * 330 * 0.95 * 0.28 * 1000 / 10000 = 3511.2 万元
        self.assertAlmostEqual(res["annual_revenue_wan"], 3511.2, places=6)

    def test_project_cashflow_length_and_endpoints(self):
        flows = sc.project_cashflow(
            energy_mwh=400, capex_wan=34000, life=15,
            peak_price=0.45, charge_price=0.25,
            capacity_comp_rate=0.28, ancillary=2000,
        )
        self.assertEqual(len(flows), 16)  # year 0 + years 1..15
        self.assertEqual(flows[0], -34000)
        # Augmentation year (year 8) should dip compared to year 7
        self.assertLess(flows[8], flows[7])
        # Final year includes residual value so it jumps over year 14
        self.assertGreater(flows[15], flows[14])

    def test_compute_irr_known_series(self):
        # -100 at t=0, +110 at t=1 => IRR = 10%
        irr = sc.compute_irr([-100.0, 110.0])
        self.assertIsNotNone(irr)
        self.assertAlmostEqual(irr, 0.10, places=5)

    def test_compute_irr_no_solution(self):
        # Strictly negative cashflows cannot cross zero
        self.assertIsNone(sc.compute_irr([-100.0, -10.0, -5.0]))

    def test_payback_period_static_and_discounted(self):
        flows = [-100.0, 40.0, 40.0, 40.0]
        pb = sc.payback_period(flows, discounted=False)
        pbd = sc.payback_period(flows, discounted=True, wacc=0.08)
        self.assertAlmostEqual(pb, 2.5, places=6)
        self.assertIsNotNone(pbd)
        self.assertGreater(pbd, pb)

    def test_payback_period_never_recovers(self):
        self.assertIsNone(sc.payback_period([-100.0, 10.0, 10.0]))

    def test_cli_subcommands(self):
        cases = [
            ["budget", "--power", "100", "--duration", "4"],
            ["lcos", "--power", "100", "--duration", "4"],
            ["arbitrage", "--power", "100", "--duration", "4", "--peak-price", "0.8", "--valley-price", "0.3"],
            ["capacity", "--power", "100", "--duration", "4", "--comp-rate", "0.28"],
            [
                "evaluate", "--power", "100", "--duration", "4",
                "--unit-cost", "0.85", "--cycles", "330", "--rte", "0.90",
                "--wacc", "0.07", "--peak-price", "0.45", "--charge-price", "0.25",
                "--capacity-comp-rate", "0.28", "--ancillary", "2000",
            ],
        ]
        for argv in cases:
            with self.subTest(argv=argv):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = sc.main(argv)
                self.assertEqual(rc, 0)
                self.assertTrue(len(buf.getvalue().strip()) > 0)


if __name__ == "__main__":
    unittest.main()
