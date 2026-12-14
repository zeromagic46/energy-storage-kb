#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Comprehensive unit tests for scripts/storage_calc.py and data/provinces.json."""

import io
import math
import unittest
from contextlib import redirect_stdout

from scripts import storage_calc as sc


class TestStorageCalc(unittest.TestCase):
    def test_investment_budget_defaults(self):
        res = sc.investment_budget(power_mw=100, duration_h=4, unit_cost=0.90)
        self.assertEqual(res["energy_mwh"], 400.0)
        self.assertAlmostEqual(res["total_capex_wan"], 36000.0, places=6)
        self.assertAlmostEqual(sum(res["breakdown_wan"].values()), res["total_capex_wan"], places=6)

    def test_yearly_discharge_and_charge_ratio_is_inverse_rte(self):
        rte = 0.88
        e_out = sc.yearly_discharge(400, 330, 0.95, 0.02, math.sqrt(rte), 1)
        e_in = sc.yearly_charge(400, 330, 0.95, 0.02, rte, 1)
        self.assertAlmostEqual(e_in / e_out, 1.0 / rte, places=9)
        y2 = sc.yearly_discharge(400, 330, 0.95, 0.02, math.sqrt(rte), 2)
        self.assertAlmostEqual(y2 / e_out, 0.98, places=6)

    def test_lcos_charge_cost_unit_and_inverse_rte_exact(self):
        """Regression test for P0 unit bug (100x) and 1/RTE charging efficiency."""
        rte = 0.80
        charge_price = 0.30
        base_no_charge = sc.lcos(
            energy_mwh=400, capex_wan=36000, rte=rte, charge_price=0.0, system_fee=0.0
        )
        with_charge = sc.lcos(
            energy_mwh=400, capex_wan=36000, rte=rte, charge_price=charge_price, system_fee=0.0
        )
        # By definition: LCOS(with charge) - LCOS(ex charge) == charge_price / RTE
        expected_delta = charge_price / rte
        self.assertAlmostEqual(
            with_charge["lcos_yuan_per_kwh"] - base_no_charge["lcos_yuan_per_kwh"],
            expected_delta,
            places=6,
        )
        self.assertAlmostEqual(
            with_charge["lcos_ex_charge_yuan_per_kwh"],
            base_no_charge["lcos_yuan_per_kwh"],
            places=6,
        )

    def test_lcos_system_fee_adds_directly_to_charge_cost(self):
        rte = 0.88
        no_fee = sc.lcos(energy_mwh=400, capex_wan=36000, rte=rte, charge_price=0.25, system_fee=0.0)
        with_fee = sc.lcos(energy_mwh=400, capex_wan=36000, rte=rte, charge_price=0.25, system_fee=0.10)
        self.assertAlmostEqual(
            with_fee["lcos_yuan_per_kwh"] - no_fee["lcos_yuan_per_kwh"],
            0.10 / rte,
            places=6,
        )

    def test_lcos_zero_energy_returns_inf(self):
        res = sc.lcos(energy_mwh=0, capex_wan=1000)
        self.assertTrue(math.isinf(res["lcos_yuan_per_kwh"]))
        self.assertTrue(math.isinf(res["lcos_ex_charge_yuan_per_kwh"]))

    def test_peak_valley_arbitrage_uses_exact_eout_ein_and_system_fee(self):
        rte = 0.90
        res = sc.peak_valley_arbitrage(
            energy_mwh=400, cycles=330, rte=rte,
            peak_price=0.65, valley_price=0.25, strategy_factor=1.0,
            dod=0.95, decay=0.02, year=1, system_fee=0.05,
        )
        e_out = 400 * 330 * 0.95 * math.sqrt(rte)
        e_in = e_out / rte
        expected_wan = (e_out * 0.65 - e_in * 0.30) * 1000 / 10000
        self.assertAlmostEqual(res["annual_revenue_wan"], expected_wan, places=6)

    def test_capacity_tariff_revenue_derating_and_factors(self):
        # Anhui/Shaanxi/Xinjiang: 100MW / 4h @ 165 元/kW·年, 6h peak -> 1100 万元/年
        r_anhui = sc.capacity_tariff_revenue(
            power_mw=100, duration_h=4, capacity_tariff=165.0, peak_duration_h=6.0
        )
        self.assertAlmostEqual(r_anhui["derate_factor"], 4.0 / 6.0, places=6)
        self.assertAlmostEqual(r_anhui["annual_revenue_wan"], 1100.0, places=6)

        # Liaoning: 100MW / 4h @ 370 元/kW·年, 8h peak, 0.98 supply-demand -> 1813 万元/年
        r_ln = sc.capacity_tariff_revenue(
            power_mw=100, duration_h=4, capacity_tariff=370.0,
            peak_duration_h=8.0, supply_demand_factor=0.98,
        )
        self.assertAlmostEqual(r_ln["annual_revenue_wan"], 1813.0, places=6)

        # Duration > peak_duration caps derate at 1.0
        r_cap = sc.capacity_tariff_revenue(
            power_mw=100, duration_h=8, capacity_tariff=165.0, peak_duration_h=6.0
        )
        self.assertEqual(r_cap["derate_factor"], 1.0)
        self.assertAlmostEqual(r_cap["annual_revenue_wan"], 1650.0, places=6)

    def test_capacity_compensation_includes_sqrt_rte_and_decay(self):
        rte = 0.90
        r1 = sc.capacity_compensation(energy_mwh=2000, cycles=330, dod=0.95, comp_rate=0.28, rte=rte, decay=0.02, year=1)
        r2 = sc.capacity_compensation(energy_mwh=2000, cycles=330, dod=0.95, comp_rate=0.28, rte=rte, decay=0.02, year=2)
        expected_y1 = 2000 * 330 * 0.95 * math.sqrt(rte) * 0.28 * 1000 / 10000
        self.assertAlmostEqual(r1["annual_revenue_wan"], expected_y1, places=6)
        self.assertAlmostEqual(r2["annual_revenue_wan"] / r1["annual_revenue_wan"], 0.98, places=6)

    def test_project_cashflow_no_double_counting_charge_cost(self):
        """When peak_price == charge_price / rte and no other revenue, year-1 arbitrage must be 0."""
        rte = 0.80
        charge_price = 0.40
        breakeven_peak = charge_price / rte  # 0.50
        flows = sc.project_cashflow(
            energy_mwh=400, capex_wan=36000, cycles=330, dod=0.95, rte=rte,
            decay=0.0, life=1, charge_price=charge_price, peak_price=breakeven_peak,
            opex_fixed_rate=0.0, residual_rate=0.0, aug_year=0,
        )
        self.assertAlmostEqual(flows[1], 0.0, places=6)

    def test_after_tax_and_equity_irr_ordering(self):
        flows = sc.project_cashflow(
            energy_mwh=400, capex_wan=36000, life=15,
            peak_price=0.70, charge_price=0.25,
            power_mw=100, duration_h=4, capacity_tariff=330.0, peak_duration_h=6.0,
            ancillary=1000.0,
        )
        at_flows = sc.after_tax_cashflow(flows, capex_wan=36000, tax_rate=0.25)
        eq_flows = sc.equity_cashflow(flows, capex_wan=36000, debt_ratio=0.70, debt_rate=0.04, debt_term=10)
        irr_pre = sc.compute_irr(flows)
        irr_post = sc.compute_irr(at_flows)
        irr_eq = sc.compute_irr(eq_flows)
        self.assertIsNotNone(irr_pre)
        self.assertIsNotNone(irr_post)
        self.assertIsNotNone(irr_eq)
        self.assertGreater(irr_pre, irr_post)
        # Positive leverage: when project return > debt rate (4%), equity IRR > post-tax unlevered IRR
        self.assertGreater(irr_eq, irr_post)

    def test_compute_irr_and_payback_edge_cases(self):
        self.assertAlmostEqual(sc.compute_irr([-100.0, 110.0]), 0.10, places=5)
        self.assertIsNone(sc.compute_irr([-100.0, -10.0, -5.0]))
        pb = sc.payback_period([-100.0, 40.0, 40.0, 40.0], discounted=False)
        pbd = sc.payback_period([-100.0, 40.0, 40.0, 40.0], discounted=True, wacc=0.08)
        self.assertAlmostEqual(pb, 2.5, places=6)
        self.assertGreater(pbd, pb)
        self.assertIsNone(sc.payback_period([-100.0, 10.0, 10.0]))

    def test_provinces_json_and_presets(self):
        provs = sc.load_provinces()
        self.assertGreaterEqual(len(provs), 15)
        ln = sc.get_province_preset("liaoning")
        self.assertEqual(ln["name"], "辽宁")
        self.assertEqual(ln["capacity_tariff"], 370.0)
        gs = sc.get_province_preset("甘肃")
        self.assertEqual(gs["capacity_tariff"], 330.0)
        with self.assertRaises(ValueError):
            sc.get_province_preset("nonexistent_province")

    def test_sensitivity_analysis_returns_sorted_rows(self):
        rows = sc.sensitivity_analysis(
            power_mw=100, duration_h=4, unit_cost=0.90,
            peak_price=0.70, charge_price=0.25,
            capacity_tariff=330.0, peak_duration_h=6.0,
        )
        self.assertGreaterEqual(len(rows), 6)
        spans = [r["span"] for r in rows]
        self.assertEqual(spans, sorted(spans, reverse=True))

    def test_cli_subcommands(self):
        cases = [
            ["provinces"],
            ["budget", "--power", "100", "--duration", "4"],
            ["lcos", "--power", "100", "--duration", "4", "--system-fee", "0.05"],
            ["arbitrage", "--power", "100", "--duration", "4", "--peak-price", "0.8", "--valley-price", "0.3"],
            ["capacity", "--power", "100", "--duration", "4", "--province", "liaoning"],
            ["capacity", "--power", "100", "--duration", "4", "--comp-rate", "0.28"],
            [
                "evaluate", "--power", "100", "--duration", "4",
                "--province", "gansu", "--peak-price", "0.65", "--charge-price", "0.25",
                "--system-fee", "0.05", "--ancillary", "1000", "--sensitivity",
            ],
            ["sensitivity", "--power", "100", "--duration", "4", "--province", "anhui"],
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
