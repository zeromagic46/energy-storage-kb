#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
storage_calc.py —— 电力储能投资预算与收益测算工具

配套 energy-storage-kb skill 使用。所有公式口径见 references/economic_models.md。

功能（命令行子命令）：
  budget     投资预算（Capex 拆分 + 总投资）
  lcos       平准化储能成本（折现全生命周期）
  arbitrage  峰谷套利年收益
  capacity   容量补偿年收益
  evaluate   一体化测算：预算 + LCOS + 多收益叠加 + IRR + 回收期

也可作为模块导入：
  from storage_calc import investment_budget, lcos, project_cashflow, compute_irr

默认参数取自 references/economic_models.md（2025-2026 行业典型值），可按项目实际覆盖。
"""

import argparse
import math
import sys
from dataclasses import dataclass, field
from typing import Optional


# ----------------------------------------------------------------------------
# 默认参数（行业典型值，可被命令行覆盖）
# ----------------------------------------------------------------------------
DEFAULTS = {
    "unit_cost": 0.85,          # 元/Wh，系统单位投资（0.66~1.05 区间取中）
    "capex_split": (0.65, 0.18, 0.12, 0.05),  # 电池 / PCS / BOP / 软成本
    "wacc": 0.08,               # 折现率（独立开发商 8~10%）
    "life": 15,                 # 项目寿命（年）
    "cycles": 330,              # 年等效满充满放次数
    "dod": 0.95,                # 放电深度
    "rte": 0.90,                # 往返效率 AC-AC
    "decay": 0.02,              # 年容量衰退率
    "opex_fixed_rate": 0.02,    # 固定 Opex 占 Capex 比例/年
    "residual_rate": 0.05,      # 期末残值占 Capex 比例
    "aug_year": 8,              # 中年期增容/更换年份（0=无）
    "aug_cost_rate": 0.30,      # 增容成本占 Capex 比例
    "charge_price": 0.31,       # 充电（低谷）电价 元/kWh
    "peak_price": 1.00,         # 放电（高峰）电价 元/kWh
    "strategy_factor": 1.0,     # 策略系数（两充两放 etc.）
    "capacity_comp_rate": 0.0,  # 容量补偿 元/kWh（放电量）
    "ancillary": 0.0,           # 辅助服务年收益（万元/年）
    "rental": 0.0,              # 容量租赁/补贴年收益（万元/年）
}


# ----------------------------------------------------------------------------
# 核心计算函数（可导入）
# ----------------------------------------------------------------------------
def investment_budget(power_mw: float, duration_h: float,
                      unit_cost: float = DEFAULTS["unit_cost"],
                      capex_split=DEFAULTS["capex_split"]) -> dict:
    """投资预算：功率(MW) × 时长(h) → 能量(MWh) → 总投资(Capex)与拆分。"""
    energy_mwh = power_mw * duration_h
    energy_wh = energy_mwh * 1_000_000
    total_capex = energy_wh * unit_cost / 10_000  # 元 → 万元
    battery, pcs, bop, soft = capex_split
    return {
        "power_mw": power_mw,
        "duration_h": duration_h,
        "energy_mwh": energy_mwh,
        "unit_cost_yuan_per_wh": unit_cost,
        "total_capex_wan": total_capex,
        "breakdown_wan": {
            "battery": total_capex * battery,
            "pcs": total_capex * pcs,
            "bop": total_capex * bop,
            "soft": total_capex * soft,
        },
        "capex_split": capex_split,
    }


def yearly_discharge(energy_mwh: float, cycles: float, dod: float,
                     decay: float, discharge_eff: float, year: int) -> float:
    """第 year 年放电量（MWh，电网侧计量）。year 从 1 开始。"""
    return energy_mwh * cycles * dod * ((1 - decay) ** (year - 1)) * discharge_eff


def lcos(energy_mwh: float, capex_wan: float,
         cycles: float = DEFAULTS["cycles"], dod: float = DEFAULTS["dod"],
         rte: float = DEFAULTS["rte"], decay: float = DEFAULTS["decay"],
         wacc: float = DEFAULTS["wacc"], life: int = DEFAULTS["life"],
         charge_price: float = DEFAULTS["charge_price"],
         opex_fixed_rate: float = DEFAULTS["opex_fixed_rate"],
         residual_rate: float = DEFAULTS["residual_rate"],
         aug_year: int = DEFAULTS["aug_year"],
         aug_cost_rate: float = DEFAULTS["aug_cost_rate"]) -> dict:
    """平准化储能成本（含充电电费），折现全生命周期。返回元/kWh。"""
    discharge_eff = math.sqrt(rte)
    charge_eff = math.sqrt(rte)
    numerator = capex_wan
    denominator = 0.0
    for t in range(1, life + 1):
        e_out = yearly_discharge(energy_mwh, cycles, dod, decay, discharge_eff, t)  # MWh
        e_in = e_out / charge_eff  # MWh
        disc = 1 / ((1 + wacc) ** t)
        om = capex_wan * opex_fixed_rate
        ce = e_in * 1000 * charge_price / 1_000_000  # 万元（MWh*1000=kWh）
        aug = capex_wan * aug_cost_rate if t == aug_year else 0.0
        oth = 0.0
        numerator += (om + ce + aug + oth) * disc
        denominator += e_out * 1000 * disc  # kWh
    rv = capex_wan * residual_rate / ((1 + wacc) ** life)
    numerator -= rv
    lcos_yuan = (numerator * 10000) / denominator if denominator > 0 else float("inf")
    return {
        "lcos_yuan_per_kwh": lcos_yuan,
        "total_discharge_kwh": denominator,
        "numerator_wan": numerator,
        "residual_wan": rv,
    }


def peak_valley_arbitrage(energy_mwh: float, cycles: float = DEFAULTS["cycles"],
                          rte: float = DEFAULTS["rte"],
                          peak_price: float = DEFAULTS["peak_price"],
                          valley_price: float = DEFAULTS["charge_price"],
                          strategy_factor: float = DEFAULTS["strategy_factor"]) -> dict:
    """峰谷套利年收益（万元）。"""
    spread = peak_price - valley_price
    annual = energy_mwh * cycles * rte * spread * strategy_factor  # MWh*元/kWh = 万元? 见下
    # energy_mwh(MWh) * cycles = MWh/年; * rte(无量纲) * spread(元/kWh)
    # 1 MWh = 1000 kWh → 元/kWh * 1000 kWh/MWh = 元/MWh; 再 * (MWh/年) = 元/年
    # 换算万元：/10000
    annual_wan = annual * 1000 / 10000
    return {
        "spread_yuan_per_kwh": spread,
        "annual_revenue_wan": annual_wan,
    }


def capacity_compensation(energy_mwh: float, cycles: float = DEFAULTS["cycles"],
                          dod: float = DEFAULTS["dod"],
                          comp_rate: float = DEFAULTS["capacity_comp_rate"]) -> dict:
    """容量补偿年收益（按放电量补偿，万元）。"""
    annual_mwh = energy_mwh * cycles * dod
    annual_wan = annual_mwh * 1000 * comp_rate / 10000
    return {
        "comp_rate_yuan_per_kwh": comp_rate,
        "annual_revenue_wan": annual_wan,
    }


def project_cashflow(energy_mwh: float, capex_wan: float,
                     cycles: float = DEFAULTS["cycles"], dod: float = DEFAULTS["dod"],
                     rte: float = DEFAULTS["rte"], decay: float = DEFAULTS["decay"],
                     wacc: float = DEFAULTS["wacc"], life: int = DEFAULTS["life"],
                     charge_price: float = DEFAULTS["charge_price"],
                     peak_price: float = DEFAULTS["peak_price"],
                     strategy_factor: float = DEFAULTS["strategy_factor"],
                     capacity_comp_rate: float = DEFAULTS["capacity_comp_rate"],
                     ancillary: float = DEFAULTS["ancillary"],
                     rental: float = DEFAULTS["rental"],
                     opex_fixed_rate: float = DEFAULTS["opex_fixed_rate"],
                     residual_rate: float = DEFAULTS["residual_rate"],
                     aug_year: int = DEFAULTS["aug_year"],
                     aug_cost_rate: float = DEFAULTS["aug_cost_rate"]) -> list:
    """逐年全投资现金流（万元）。第0年=-Capex，末年含残值。"""
    discharge_eff = math.sqrt(rte)
    flows = [-capex_wan]
    for t in range(1, life + 1):
        arb = peak_valley_arbitrage(energy_mwh, cycles, rte, peak_price,
                                    charge_price, strategy_factor)["annual_revenue_wan"]
        cap = capacity_compensation(energy_mwh, cycles, dod, capacity_comp_rate)["annual_revenue_wan"]
        # 充电电费（成本，万元）：放电量/效率 * 充电价
        e_out = yearly_discharge(energy_mwh, cycles, dod, decay, discharge_eff, t)
        e_in = e_out / math.sqrt(rte)
        ce = e_in * 1000 * charge_price / 1_000_000
        om = capex_wan * opex_fixed_rate
        aug = capex_wan * aug_cost_rate if t == aug_year else 0.0
        rv = capex_wan * residual_rate if t == life else 0.0
        net = arb + cap + ancillary + rental - ce - om - aug + rv
        flows.append(net)
    return flows


def compute_irr(flows: list, lo=0.0, hi=1.0, tol=1e-6, max_iter=200) -> Optional[float]:
    """IRR：二分法求 NPV=0 的折现率。无正解返回 None。"""
    def npv(rate):
        return sum(f / ((1 + rate) ** i) for i, f in enumerate(flows))
    if npv(lo) * npv(hi) > 0:
        # 扩大搜索区间
        hi = 2.0
        if npv(lo) * npv(hi) > 0:
            return None
    for _ in range(max_iter):
        mid = (lo + hi) / 2
        v = npv(mid)
        if abs(v) < tol:
            return mid
        if npv(lo) * v < 0:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def payback_period(flows: list, discounted: bool = False,
                   wacc: float = DEFAULTS["wacc"]) -> Optional[float]:
    """回收期（年）。discounted=True 用折现现金流。"""
    cum = 0.0
    for i, f in enumerate(flows):
        val = f / ((1 + wacc) ** i) if discounted else f
        prev = cum
        cum += val
        if cum >= 0:
            if val == 0:
                return float(i)
            frac = -prev / val
            return i - 1 + frac
    return None


# ----------------------------------------------------------------------------
# CLI 输出辅助
# ----------------------------------------------------------------------------
def _fmt_wan(x: float) -> str:
    return f"{x:,.1f} 万元"


def _print_budget(b: dict):
    print("【投资预算】")
    print(f"  功率×时长      : {b['power_mw']} MW × {b['duration_h']} h = {b['energy_mwh']} MWh")
    print(f"  单位投资       : {b['unit_cost_yuan_per_wh']} 元/Wh")
    print(f"  总投资 Capex   : {_fmt_wan(b['total_capex_wan'])}")
    print("  Capex 拆分:")
    names = ["电池包", "PCS/逆变器", "BOP(土建等)", "软成本"]
    for n, v in zip(names, b["breakdown_wan"].values()):
        pct = v / b["total_capex_wan"] * 100
        print(f"    - {n:<12}: {_fmt_wan(v)}  ({pct:.0f}%)")


def _print_lcos(r: dict):
    print(f"【LCOS】")
    print(f"  平准化储能成本 : {r['lcos_yuan_per_kwh']:.3f} 元/kWh（含充电电费）")
    print(f"  全生命周期放电 : {r['total_discharge_kwh']:,.0f} kWh")
    print(f"  期末残值现值   : {_fmt_wan(r['residual_wan'])}")


def _print_eval(args):
    b = investment_budget(args.power, args.duration, args.unit_cost)
    _print_budget(b)
    print()
    lc = lcos(b["energy_mwh"], b["total_capex_wan"],
              cycles=args.cycles, dod=args.dod, rte=args.rte, decay=args.decay,
              wacc=args.wacc, life=args.life, charge_price=args.charge_price,
              opex_fixed_rate=args.opex_fixed_rate, residual_rate=args.residual_rate,
              aug_year=args.aug_year, aug_cost_rate=args.aug_cost_rate)
    _print_lcos(lc)
    print()
    arb = peak_valley_arbitrage(b["energy_mwh"], args.cycles, args.rte,
                                args.peak_price, args.charge_price, args.strategy)
    cap = capacity_compensation(b["energy_mwh"], args.cycles, args.dod, args.capacity_comp_rate)
    print("【收益分项（年）】")
    print(f"  峰谷套利       : {_fmt_wan(arb['annual_revenue_wan'])}  (价差 {arb['spread_yuan_per_kwh']:.2f} 元/kWh)")
    print(f"  容量补偿       : {_fmt_wan(cap['annual_revenue_wan'])}  (补偿 {cap['comp_rate_yuan_per_kwh']:.3f} 元/kWh)")
    print(f"  辅助服务       : {_fmt_wan(args.ancillary)}")
    print(f"  容量租赁/补贴  : {_fmt_wan(args.rental)}")
    print()
    flows = project_cashflow(b["energy_mwh"], b["total_capex_wan"],
                             cycles=args.cycles, dod=args.dod, rte=args.rte, decay=args.decay,
                             wacc=args.wacc, life=args.life, charge_price=args.charge_price,
                             peak_price=args.peak_price, strategy_factor=args.strategy,
                             capacity_comp_rate=args.capacity_comp_rate,
                             ancillary=args.ancillary, rental=args.rental,
                             opex_fixed_rate=args.opex_fixed_rate,
                             residual_rate=args.residual_rate,
                             aug_year=args.aug_year, aug_cost_rate=args.aug_cost_rate)
    irr = compute_irr(flows)
    pb = payback_period(flows)
    pbd = payback_period(flows, discounted=True, wacc=args.wacc)
    print("【投资回报】")
    print(f"  全投资 IRR     : {irr*100:.2f}%" if irr is not None else "  全投资 IRR     : 无解（现金流不跨零）")
    print(f"  静态回收期     : {pb:.2f} 年" if pb is not None else "  静态回收期     : 无法回收")
    print(f"  折现回收期     : {pbd:.2f} 年" if pbd is not None else "  折现回收期     : 无法回收")


# ----------------------------------------------------------------------------
# CLI 入口
# ----------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="电力储能投资预算与收益测算工具 (energy-storage-kb)")
    sub = p.add_subparsers(dest="cmd", required=True)

    # budget
    pb = sub.add_parser("budget", help="投资预算")
    pb.add_argument("--power", type=float, required=True, help="功率 MW")
    pb.add_argument("--duration", type=float, required=True, help="时长 h")
    pb.add_argument("--unit-cost", type=float, default=DEFAULTS["unit_cost"], help="元/Wh")

    # lcos
    pl = sub.add_parser("lcos", help="LCOS 平准化储能成本")
    pl.add_argument("--power", type=float, required=True)
    pl.add_argument("--duration", type=float, required=True)
    pl.add_argument("--unit-cost", type=float, default=DEFAULTS["unit_cost"])
    _add_common(pl)

    # arbitrage
    pa = sub.add_parser("arbitrage", help="峰谷套利年收益")
    pa.add_argument("--power", type=float, required=True)
    pa.add_argument("--duration", type=float, required=True)
    pa.add_argument("--cycles", type=float, default=DEFAULTS["cycles"])
    pa.add_argument("--rte", type=float, default=DEFAULTS["rte"])
    pa.add_argument("--peak-price", type=float, default=DEFAULTS["peak_price"])
    pa.add_argument("--valley-price", type=float, default=DEFAULTS["charge_price"])
    pa.add_argument("--strategy", type=float, default=DEFAULTS["strategy_factor"])

    # capacity
    pc = sub.add_parser("capacity", help="容量补偿年收益")
    pc.add_argument("--power", type=float, required=True)
    pc.add_argument("--duration", type=float, required=True)
    pc.add_argument("--cycles", type=float, default=DEFAULTS["cycles"])
    pc.add_argument("--dod", type=float, default=DEFAULTS["dod"])
    pc.add_argument("--comp-rate", type=float, default=DEFAULTS["capacity_comp_rate"], help="元/kWh")

    # evaluate
    pe = sub.add_parser("evaluate", help="一体化测算")
    pe.add_argument("--power", type=float, required=True)
    pe.add_argument("--duration", type=float, required=True)
    pe.add_argument("--unit-cost", type=float, default=DEFAULTS["unit_cost"])
    _add_common(pe)
    pe.add_argument("--peak-price", type=float, default=DEFAULTS["peak_price"])
    pe.add_argument("--strategy", type=float, default=DEFAULTS["strategy_factor"])
    pe.add_argument("--capacity-comp-rate", type=float, default=DEFAULTS["capacity_comp_rate"])
    pe.add_argument("--ancillary", type=float, default=DEFAULTS["ancillary"], help="辅助服务 万元/年")
    pe.add_argument("--rental", type=float, default=DEFAULTS["rental"], help="容量租赁/补贴 万元/年")

    return p


def _add_common(p):
    p.add_argument("--cycles", type=float, default=DEFAULTS["cycles"])
    p.add_argument("--dod", type=float, default=DEFAULTS["dod"])
    p.add_argument("--rte", type=float, default=DEFAULTS["rte"])
    p.add_argument("--decay", type=float, default=DEFAULTS["decay"])
    p.add_argument("--wacc", type=float, default=DEFAULTS["wacc"])
    p.add_argument("--life", type=int, default=DEFAULTS["life"])
    p.add_argument("--charge-price", type=float, default=DEFAULTS["charge_price"])
    p.add_argument("--opex-fixed-rate", type=float, default=DEFAULTS["opex_fixed_rate"])
    p.add_argument("--residual-rate", type=float, default=DEFAULTS["residual_rate"])
    p.add_argument("--aug-year", type=int, default=DEFAULTS["aug_year"])
    p.add_argument("--aug-cost-rate", type=float, default=DEFAULTS["aug_cost_rate"])


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.cmd == "budget":
        b = investment_budget(args.power, args.duration, args.unit_cost)
        _print_budget(b)
    elif args.cmd == "lcos":
        b = investment_budget(args.power, args.duration, args.unit_cost)
        r = lcos(b["energy_mwh"], b["total_capex_wan"],
                 cycles=args.cycles, dod=args.dod, rte=args.rte, decay=args.decay,
                 wacc=args.wacc, life=args.life, charge_price=args.charge_price,
                 opex_fixed_rate=args.opex_fixed_rate, residual_rate=args.residual_rate,
                 aug_year=args.aug_year, aug_cost_rate=args.aug_cost_rate)
        _print_budget(b)
        print()
        _print_lcos(r)
    elif args.cmd == "arbitrage":
        b = investment_budget(args.power, args.duration, args.unit_cost if hasattr(args, "unit_cost") else DEFAULTS["unit_cost"])
        r = peak_valley_arbitrage(b["energy_mwh"], args.cycles, args.rte,
                                  args.peak_price, args.valley_price, args.strategy)
        print(f"【峰谷套利年收益】 {_fmt_wan(r['annual_revenue_wan'])}  (价差 {r['spread_yuan_per_kwh']:.2f} 元/kWh)")
    elif args.cmd == "capacity":
        b = investment_budget(args.power, args.duration, args.unit_cost if hasattr(args, "unit_cost") else DEFAULTS["unit_cost"])
        r = capacity_compensation(b["energy_mwh"], args.cycles, args.dod, args.comp_rate)
        print(f"【容量补偿年收益】 {_fmt_wan(r['annual_revenue_wan'])}  (补偿 {r['comp_rate_yuan_per_kwh']:.3f} 元/kWh)")
    elif args.cmd == "evaluate":
        _print_eval(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
