#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
storage_calc.py —— 电力储能投资预算与收益测算工具（2026-12 升级版）

配套 energy-storage-kb skill 使用。所有公式口径见 references/economic_models.md。

功能（命令行子命令）：
  budget       投资预算（Capex 拆分 + 总投资）
  lcos         平准化储能成本（折现全生命周期，同时输出含/不含充电电费双口径）
  arbitrage    峰谷套利首年净收益（含 DoD、往返效率损耗与系统运行费）
  capacity     容量收益（支持主流按容量电价 元/kW·年 + 顶峰折算，及按放电量 元/kWh）
  evaluate     一体化测算：预算 + LCOS + 收益分项 + 税前/税后/资本金 IRR + 回收期 + 可选敏感性
  sensitivity  单因素 IRR 敏感性分析（龙卷风表）
  provinces    列出内置 15 省容量电价/补偿标准（数据源 data/provinces.json）

也可作为模块导入：
  from scripts.storage_calc import (
      investment_budget, lcos, peak_valley_arbitrage, capacity_compensation,
      capacity_tariff_revenue, project_cashflow, after_tax_cashflow,
      equity_cashflow, compute_irr, payback_period, sensitivity_analysis,
      load_provinces, get_province_preset,
  )
"""

from __future__ import annotations

import argparse
import json
import math
import pathlib
import sys
from typing import Optional


# ----------------------------------------------------------------------------
# 默认参数（2026 下半年行业典型值，可被命令行或省份预设覆盖）
# ----------------------------------------------------------------------------
DEFAULTS = {
    "unit_cost": 0.90,            # 元/Wh，含 EPC 系统单位投资（2026H2 4h EPC 典型 0.87~0.99）
    "capex_split": (0.60, 0.18, 0.14, 0.08),  # 电池包 / PCS / BOP / 软成本
    "wacc": 0.07,                 # 折现率（国央企 5~7%、独立开发商 8~10%）
    "life": 15,                   # 项目寿命（年）
    "cycles": 330,                # 年等效满充满放次数
    "dod": 0.95,                  # 放电深度
    "rte": 0.88,                  # 往返效率 AC-AC（主流 LFP 液冷 87~90%）
    "decay": 0.02,                # 年容量衰退率
    "opex_fixed_rate": 0.02,      # 固定 Opex 占 Capex 比例/年
    "residual_rate": 0.05,        # 期末残值占 Capex 比例
    "aug_year": 8,                # 中年期增容/更换年份（0=无）
    "aug_cost_rate": 0.25,        # 增容成本占 Capex 比例
    "charge_price": 0.25,         # 充电（低谷）裸电价 元/kWh
    "system_fee": 0.0,            # 充电端系统运行费/附加分摊 元/kWh（2026 部分省 0.05~0.15）
    "peak_price": 0.65,           # 放电（高峰）电价 元/kWh
    "strategy_factor": 1.0,       # 策略系数（默认 1.0）
    "capacity_tariff": 0.0,       # 容量电价/可靠容量补偿 元/kW·年（2026-2027 主流）
    "peak_duration": 6.0,         # 省份顶峰折算基准时长（小时），<=0 表示不折算
    "supply_demand_factor": 1.0,  # 容量供需系数（如辽宁 0.98）
    "assessment_factor": 1.0,     # 调度/考核实得系数（0~1）
    "capacity_comp_rate": 0.0,    # 按放电量补偿 元/kWh（如内蒙古 2026 现行 0.28）
    "ancillary": 0.0,             # 辅助服务年收益（万元/年）
    "rental": 0.0,                # 容量租赁/虚拟电厂等增值年收益（万元/年）
    "tax_rate": 0.25,             # 企业所得税率（默认 25%）
    "debt_ratio": 0.70,           # 贷款比例（用于资本金 IRR 测算，默认 70%）
    "debt_rate": 0.04,            # 长期贷款年利率（默认 4.0%）
    "debt_term": 10,              # 贷款期限（年，等额本息）
}

_PROVINCES_PATH = pathlib.Path(__file__).resolve().parent.parent / "data" / "provinces.json"


# ----------------------------------------------------------------------------
# 省份政策数据加载（单一事实源 data/provinces.json）
# ----------------------------------------------------------------------------
def load_provinces() -> list[dict]:
    """加载 data/provinces.json 中的 15 省容量电价/补偿配置。"""
    if not _PROVINCES_PATH.exists():
        return []
    payload = json.loads(_PROVINCES_PATH.read_text(encoding="utf-8"))
    return payload.get("provinces", [])


def get_province_preset(key: str) -> dict:
    """按英文 id（如 'liaoning'）或中文名（如 '辽宁'）查找省份预设。"""
    norm = key.strip().lower()
    for p in load_provinces():
        if p["id"].lower() == norm or p["name"] == key.strip():
            return p
    available = ", ".join(f"{p['id']}({p['name']})" for p in load_provinces())
    raise ValueError(f"未找到省份预设 '{key}'，可选：{available}")


# ----------------------------------------------------------------------------
# 核心计算函数（可导入）
# ----------------------------------------------------------------------------
def investment_budget(
    power_mw: float,
    duration_h: float,
    unit_cost: float = DEFAULTS["unit_cost"],
    capex_split: tuple[float, float, float, float] = DEFAULTS["capex_split"],
) -> dict:
    """投资预算：功率(MW) × 时长(h) → 能量(MWh) → 总投资(Capex, 万元)与拆分。"""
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


def yearly_discharge(
    energy_mwh: float,
    cycles: float,
    dod: float,
    decay: float,
    discharge_eff: float,
    year: int,
) -> float:
    """第 year 年放电量（MWh，计量边界处）。year 从 1 开始。"""
    return energy_mwh * cycles * dod * ((1.0 - decay) ** (year - 1)) * discharge_eff


def yearly_charge(
    energy_mwh: float,
    cycles: float,
    dod: float,
    decay: float,
    rte: float,
    year: int,
) -> float:
    """第 year 年充电量（MWh，电网侧计费）。满足 e_in / e_out = 1 / RTE。"""
    if rte <= 0:
        raise ValueError("rte 必须大于 0")
    discharge_eff = math.sqrt(rte)
    e_out = yearly_discharge(energy_mwh, cycles, dod, decay, discharge_eff, year)
    return e_out / rte


def lcos(
    energy_mwh: float,
    capex_wan: float,
    cycles: float = DEFAULTS["cycles"],
    dod: float = DEFAULTS["dod"],
    rte: float = DEFAULTS["rte"],
    decay: float = DEFAULTS["decay"],
    wacc: float = DEFAULTS["wacc"],
    life: int = DEFAULTS["life"],
    charge_price: float = DEFAULTS["charge_price"],
    system_fee: float = DEFAULTS["system_fee"],
    opex_fixed_rate: float = DEFAULTS["opex_fixed_rate"],
    residual_rate: float = DEFAULTS["residual_rate"],
    aug_year: int = DEFAULTS["aug_year"],
    aug_cost_rate: float = DEFAULTS["aug_cost_rate"],
) -> dict:
    """
    平准化储能成本（折现全生命周期），同时输出：
      - lcos_yuan_per_kwh           : 含充电电费与系统运行费（元/kWh）
      - lcos_ex_charge_yuan_per_kwh : 不含充电能量（LCOE 口径，元/kWh）
    单位换算：MWh × 1000 kWh/MWh × 元/kWh ÷ 10_000 = 万元。
    """
    discharge_eff = math.sqrt(rte)
    eff_charge_price = charge_price + system_fee
    numerator_ex_charge = capex_wan
    charge_cost_pv_wan = 0.0
    denominator_kwh = 0.0

    for t in range(1, life + 1):
        e_out = yearly_discharge(energy_mwh, cycles, dod, decay, discharge_eff, t)  # MWh
        e_in = e_out / rte  # MWh，满足 e_in / e_out = 1 / RTE
        disc = 1.0 / ((1.0 + wacc) ** t)
        om = capex_wan * opex_fixed_rate
        ce = (e_in * 1000.0 * eff_charge_price) / 10_000.0  # 万元
        aug = capex_wan * aug_cost_rate if (aug_year > 0 and t == aug_year) else 0.0
        numerator_ex_charge += (om + aug) * disc
        charge_cost_pv_wan += ce * disc
        denominator_kwh += e_out * 1000.0 * disc  # 折现放电量 kWh

    rv = capex_wan * residual_rate / ((1.0 + wacc) ** life)
    numerator_ex_charge -= rv
    numerator_total = numerator_ex_charge + charge_cost_pv_wan

    if denominator_kwh > 0:
        lcos_total = (numerator_total * 10_000.0) / denominator_kwh
        lcos_ex = (numerator_ex_charge * 10_000.0) / denominator_kwh
    else:
        lcos_total = float("inf")
        lcos_ex = float("inf")

    return {
        "lcos_yuan_per_kwh": lcos_total,
        "lcos_ex_charge_yuan_per_kwh": lcos_ex,
        "total_discharge_kwh": denominator_kwh,
        "numerator_wan": numerator_total,
        "charge_cost_pv_wan": charge_cost_pv_wan,
        "residual_wan": rv,
    }


def peak_valley_arbitrage(
    energy_mwh: float,
    cycles: float = DEFAULTS["cycles"],
    rte: float = DEFAULTS["rte"],
    peak_price: float = DEFAULTS["peak_price"],
    valley_price: float = DEFAULTS["charge_price"],
    strategy_factor: float = DEFAULTS["strategy_factor"],
    dod: float = DEFAULTS["dod"],
    decay: float = DEFAULTS["decay"],
    year: int = 1,
    system_fee: float = DEFAULTS["system_fee"],
) -> dict:
    """
    第 year 年峰谷套利净收益（万元），严格按 economic_models.md §5 口径：
      净套利收益 = (年放电量 × 高峰电价 − 年充电量 × (低谷电价 + 系统运行费)) × 策略系数
    其中 年放电量 = 容量 × 循环次数 × DoD × (1−衰减)^(t−1) × √RTE，年充电量 = 年放电量 / RTE。
    """
    discharge_eff = math.sqrt(rte)
    e_out = yearly_discharge(energy_mwh, cycles, dod, decay, discharge_eff, year)  # MWh
    e_in = e_out / rte  # MWh
    eff_charge_price = valley_price + system_fee
    discharge_rev_wan = (e_out * 1000.0 * peak_price) / 10_000.0
    charge_cost_wan = (e_in * 1000.0 * eff_charge_price) / 10_000.0
    net_wan = (discharge_rev_wan - charge_cost_wan) * strategy_factor
    return {
        "spread_yuan_per_kwh": peak_price - eff_charge_price,
        "effective_charge_price": eff_charge_price,
        "discharge_mwh": e_out,
        "charge_mwh": e_in,
        "discharge_revenue_wan": discharge_rev_wan * strategy_factor,
        "charge_cost_wan": charge_cost_wan * strategy_factor,
        "annual_revenue_wan": net_wan,
    }


def capacity_compensation(
    energy_mwh: float,
    cycles: float = DEFAULTS["cycles"],
    dod: float = DEFAULTS["dod"],
    comp_rate: float = DEFAULTS["capacity_comp_rate"],
    rte: float = DEFAULTS["rte"],
    decay: float = DEFAULTS["decay"],
    year: int = 1,
) -> dict:
    """按放电量补偿的第 year 年收益（元/kWh，万元），如内蒙古 2026 现行 0.28 元/kWh。"""
    discharge_eff = math.sqrt(rte)
    annual_mwh = yearly_discharge(energy_mwh, cycles, dod, decay, discharge_eff, year)
    annual_wan = (annual_mwh * 1000.0 * comp_rate) / 10_000.0
    return {
        "comp_rate_yuan_per_kwh": comp_rate,
        "discharge_mwh": annual_mwh,
        "annual_revenue_wan": annual_wan,
    }


def capacity_tariff_revenue(
    power_mw: float,
    duration_h: float,
    capacity_tariff: float = DEFAULTS["capacity_tariff"],
    peak_duration_h: float = DEFAULTS["peak_duration"],
    supply_demand_factor: float = DEFAULTS["supply_demand_factor"],
    assessment_factor: float = DEFAULTS["assessment_factor"],
) -> dict:
    """
    按容量电价 / 可靠容量补偿年收益（元/kW·年，万元），2026–2027 绝大多数省份主流口径：
      折算系数 = min(1, 满功率放电时长 / 省份顶峰时长)（peak_duration_h <= 0 时取 1.0）
      年收益(万元) = 功率(MW) × 1000 kW/MW × 容量电价(元/kW·年) × 折算系数 × 供需系数 × 考核系数 / 10_000
    """
    derate = 1.0 if peak_duration_h <= 0 else min(1.0, duration_h / peak_duration_h)
    effective_tariff = capacity_tariff * derate * supply_demand_factor * assessment_factor
    annual_wan = (power_mw * 1000.0 * effective_tariff) / 10_000.0
    return {
        "nominal_tariff_yuan_per_kw_yr": capacity_tariff,
        "peak_duration_h": peak_duration_h,
        "derate_factor": derate,
        "supply_demand_factor": supply_demand_factor,
        "assessment_factor": assessment_factor,
        "effective_tariff_yuan_per_kw_yr": effective_tariff,
        "annual_revenue_wan": annual_wan,
    }


def project_cashflow(
    energy_mwh: float,
    capex_wan: float,
    cycles: float = DEFAULTS["cycles"],
    dod: float = DEFAULTS["dod"],
    rte: float = DEFAULTS["rte"],
    decay: float = DEFAULTS["decay"],
    wacc: float = DEFAULTS["wacc"],
    life: int = DEFAULTS["life"],
    charge_price: float = DEFAULTS["charge_price"],
    peak_price: float = DEFAULTS["peak_price"],
    strategy_factor: float = DEFAULTS["strategy_factor"],
    capacity_comp_rate: float = DEFAULTS["capacity_comp_rate"],
    ancillary: float = DEFAULTS["ancillary"],
    rental: float = DEFAULTS["rental"],
    opex_fixed_rate: float = DEFAULTS["opex_fixed_rate"],
    residual_rate: float = DEFAULTS["residual_rate"],
    aug_year: int = DEFAULTS["aug_year"],
    aug_cost_rate: float = DEFAULTS["aug_cost_rate"],
    system_fee: float = DEFAULTS["system_fee"],
    power_mw: Optional[float] = None,
    duration_h: Optional[float] = None,
    capacity_tariff: float = DEFAULTS["capacity_tariff"],
    peak_duration_h: float = DEFAULTS["peak_duration"],
    supply_demand_factor: float = DEFAULTS["supply_demand_factor"],
    assessment_factor: float = DEFAULTS["assessment_factor"],
) -> list[float]:
    """
    逐年全投资税前现金流（万元）。第 0 年 = -Capex，末年含残值。
    已修复重复扣减充电成本、单位错误、遗漏衰减/DoD 等问题：
      净现金流_t = 套利净收益_t(已扣充电电费与系统运行费) + 容量电价收益 + 放电量补偿_t
                   + 辅助服务 + 租赁/VPP − 运维 − 增容 + 残值
    """
    cap_tariff_wan = 0.0
    if capacity_tariff > 0:
        if power_mw is None or duration_h is None:
            raise ValueError("使用 capacity_tariff 时必须传入 power_mw 和 duration_h")
        cap_tariff_wan = capacity_tariff_revenue(
            power_mw,
            duration_h,
            capacity_tariff=capacity_tariff,
            peak_duration_h=peak_duration_h,
            supply_demand_factor=supply_demand_factor,
            assessment_factor=assessment_factor,
        )["annual_revenue_wan"]

    flows = [-capex_wan]
    for t in range(1, life + 1):
        arb = peak_valley_arbitrage(
            energy_mwh,
            cycles=cycles,
            rte=rte,
            peak_price=peak_price,
            valley_price=charge_price,
            strategy_factor=strategy_factor,
            dod=dod,
            decay=decay,
            year=t,
            system_fee=system_fee,
        )["annual_revenue_wan"]
        cap_kwh = capacity_compensation(
            energy_mwh,
            cycles=cycles,
            dod=dod,
            comp_rate=capacity_comp_rate,
            rte=rte,
            decay=decay,
            year=t,
        )["annual_revenue_wan"]
        om = capex_wan * opex_fixed_rate
        aug = capex_wan * aug_cost_rate if (aug_year > 0 and t == aug_year) else 0.0
        rv = capex_wan * residual_rate if t == life else 0.0
        net = arb + cap_tariff_wan + cap_kwh + ancillary + rental - om - aug + rv
        flows.append(net)
    return flows


def after_tax_cashflow(
    pretax_flows: list[float],
    capex_wan: float,
    tax_rate: float = DEFAULTS["tax_rate"],
    residual_rate: float = DEFAULTS["residual_rate"],
    aug_year: int = DEFAULTS["aug_year"],
    aug_cost_rate: float = DEFAULTS["aug_cost_rate"],
) -> list[float]:
    """
    全投资税后现金流（万元）：采用直线折旧法（初始 Capex 按寿命期折旧至残值，增容在剩余年限折旧），
    亏损年份暂简化为当期不纳税（无负所得税）。
    """
    life = len(pretax_flows) - 1
    if life <= 0:
        return list(pretax_flows)
    base_dep = capex_wan * (1.0 - residual_rate) / life
    aug_cost = capex_wan * aug_cost_rate if (0 < aug_year <= life) else 0.0
    aug_rem_years = max(1, life - aug_year + 1) if aug_cost > 0 else 1
    aug_dep = aug_cost / aug_rem_years if aug_cost > 0 else 0.0

    out = [pretax_flows[0]]
    for t in range(1, life + 1):
        cf = pretax_flows[t]
        aug_t = aug_cost if (aug_cost > 0 and t == aug_year) else 0.0
        rv_t = capex_wan * residual_rate if t == life else 0.0
        ebitda = cf + aug_t - rv_t  # 经营现金净流入（还原资本性支出与残值）
        dep = base_dep + (aug_dep if (aug_cost > 0 and t >= aug_year) else 0.0)
        ebt = ebitda - dep
        tax = max(0.0, ebt) * tax_rate
        out.append(cf - tax)
    return out


def equity_cashflow(
    pretax_flows: list[float],
    capex_wan: float,
    debt_ratio: float = DEFAULTS["debt_ratio"],
    debt_rate: float = DEFAULTS["debt_rate"],
    debt_term: int = DEFAULTS["debt_term"],
    tax_rate: float = DEFAULTS["tax_rate"],
    residual_rate: float = DEFAULTS["residual_rate"],
    aug_year: int = DEFAULTS["aug_year"],
    aug_cost_rate: float = DEFAULTS["aug_cost_rate"],
) -> list[float]:
    """
    资本金税后现金流（万元）：按等额本息还本付息，利息支出允许税前抵扣。
    """
    life = len(pretax_flows) - 1
    if life <= 0:
        return list(pretax_flows)
    debt = capex_wan * debt_ratio
    equity = capex_wan * (1.0 - debt_ratio)
    term = min(debt_term, life)

    if debt > 0 and term > 0:
        if debt_rate > 0:
            pmt = debt * (debt_rate * (1.0 + debt_rate) ** term) / (((1.0 + debt_rate) ** term) - 1.0)
        else:
            pmt = debt / term
    else:
        pmt = 0.0

    base_dep = capex_wan * (1.0 - residual_rate) / life
    aug_cost = capex_wan * aug_cost_rate if (0 < aug_year <= life) else 0.0
    aug_rem_years = max(1, life - aug_year + 1) if aug_cost > 0 else 1
    aug_dep = aug_cost / aug_rem_years if aug_cost > 0 else 0.0

    balance = debt
    out = [-equity]
    for t in range(1, life + 1):
        cf = pretax_flows[t]
        aug_t = aug_cost if (aug_cost > 0 and t == aug_year) else 0.0
        rv_t = capex_wan * residual_rate if t == life else 0.0
        ebitda = cf + aug_t - rv_t
        dep = base_dep + (aug_dep if (aug_cost > 0 and t >= aug_year) else 0.0)

        if t <= term and balance > 1e-9:
            interest = balance * debt_rate
            principal = min(balance, pmt - interest)
            balance = max(0.0, balance - principal)
        else:
            interest = 0.0
            principal = 0.0

        ebt = ebitda - dep - interest
        tax = max(0.0, ebt) * tax_rate
        out.append(cf - interest - principal - tax)
    return out


def compute_irr(
    flows: list[float],
    lo: float = -0.5,
    hi: float = 2.0,
    tol: float = 1e-6,
    max_iter: int = 200,
) -> Optional[float]:
    """IRR：二分法求 NPV = 0 的折现率（支持负收益至高收益区间）。无解返回 None。"""
    def npv(rate: float) -> float:
        return sum(f / ((1.0 + rate) ** i) for i, f in enumerate(flows))

    # 先在 [0, 1] 寻找常规正解，再扩展至 [-0.5, 5.0]
    for a, b in ((0.0, 1.0), (0.0, 2.0), (0.0, 5.0), (lo, hi)):
        va, vb = npv(a), npv(b)
        if abs(va) < tol:
            return a
        if abs(vb) < tol:
            return b
        if va * vb < 0:
            left, right = a, b
            v_left = va
            for _ in range(max_iter):
                mid = (left + right) / 2.0
                v_mid = npv(mid)
                if abs(v_mid) < tol or (right - left) < 1e-9:
                    return mid
                if v_left * v_mid < 0:
                    right = mid
                else:
                    left = mid
                    v_left = v_mid
            return (left + right) / 2.0
    return None


def payback_period(
    flows: list[float],
    discounted: bool = False,
    wacc: float = DEFAULTS["wacc"],
) -> Optional[float]:
    """回收期（年）。discounted=True 用折现现金流。"""
    cum = 0.0
    for i, f in enumerate(flows):
        val = f / ((1.0 + wacc) ** i) if discounted else f
        prev = cum
        cum += val
        if cum >= 0:
            if i == 0:
                return 0.0
            if val == 0:
                return float(i)
            return i - 1 + (-prev / val)
    return None


def sensitivity_analysis(
    power_mw: float,
    duration_h: float,
    **kwargs,
) -> list[dict]:
    """
    单因素税前全投资 IRR 敏感性分析（龙卷风分析）。
    返回按影响幅度降序排列的因子列表。
    """
    params = {
        "unit_cost": DEFAULTS["unit_cost"],
        "cycles": DEFAULTS["cycles"],
        "dod": DEFAULTS["dod"],
        "rte": DEFAULTS["rte"],
        "decay": DEFAULTS["decay"],
        "wacc": DEFAULTS["wacc"],
        "life": DEFAULTS["life"],
        "charge_price": DEFAULTS["charge_price"],
        "system_fee": DEFAULTS["system_fee"],
        "peak_price": DEFAULTS["peak_price"],
        "strategy_factor": DEFAULTS["strategy_factor"],
        "capacity_tariff": DEFAULTS["capacity_tariff"],
        "peak_duration_h": DEFAULTS["peak_duration"],
        "supply_demand_factor": DEFAULTS["supply_demand_factor"],
        "assessment_factor": DEFAULTS["assessment_factor"],
        "capacity_comp_rate": DEFAULTS["capacity_comp_rate"],
        "ancillary": DEFAULTS["ancillary"],
        "rental": DEFAULTS["rental"],
        "opex_fixed_rate": DEFAULTS["opex_fixed_rate"],
        "residual_rate": DEFAULTS["residual_rate"],
        "aug_year": DEFAULTS["aug_year"],
        "aug_cost_rate": DEFAULTS["aug_cost_rate"],
    }
    params.update(kwargs)

    def _eval_irr(p: dict) -> Optional[float]:
        b = investment_budget(power_mw, duration_h, p["unit_cost"])
        flows = project_cashflow(
            b["energy_mwh"],
            b["total_capex_wan"],
            cycles=p["cycles"],
            dod=p["dod"],
            rte=p["rte"],
            decay=p["decay"],
            wacc=p["wacc"],
            life=p["life"],
            charge_price=p["charge_price"],
            peak_price=p["peak_price"],
            strategy_factor=p["strategy_factor"],
            capacity_comp_rate=p["capacity_comp_rate"],
            ancillary=p["ancillary"],
            rental=p["rental"],
            opex_fixed_rate=p["opex_fixed_rate"],
            residual_rate=p["residual_rate"],
            aug_year=p["aug_year"],
            aug_cost_rate=p["aug_cost_rate"],
            system_fee=p["system_fee"],
            power_mw=power_mw,
            duration_h=duration_h,
            capacity_tariff=p["capacity_tariff"],
            peak_duration_h=p["peak_duration_h"],
            supply_demand_factor=p["supply_demand_factor"],
            assessment_factor=p["assessment_factor"],
        )
        return compute_irr(flows)

    base_irr = _eval_irr(params)

    factors = [
        ("单位投资 (±15%)", "unit_cost", lambda v: v * 0.85, lambda v: v * 1.15),
        ("放电高峰电价 (±0.05元)", "peak_price", lambda v: max(0.0, v - 0.05), lambda v: v + 0.05),
        ("系统运行费 (+0.05/-0.05元)", "system_fee", lambda v: max(0.0, v - 0.05), lambda v: v + 0.05),
        ("年循环次数 (±15%)", "cycles", lambda v: v * 0.85, lambda v: v * 1.15),
        ("往返效率 RTE (±3pct)", "rte", lambda v: max(0.5, v - 0.03), lambda v: min(0.98, v + 0.03)),
    ]
    if params["capacity_tariff"] > 0:
        factors.append(("容量电价标准 (±20%)", "capacity_tariff", lambda v: v * 0.80, lambda v: v * 1.20))
    if params["capacity_comp_rate"] > 0:
        factors.append(("放电量补偿 (±20%)", "capacity_comp_rate", lambda v: v * 0.80, lambda v: v * 1.20))

    results = []
    for label, field, lo_fn, hi_fn in factors:
        p_lo = dict(params)
        p_lo[field] = lo_fn(params[field])
        p_hi = dict(params)
        p_hi[field] = hi_fn(params[field])
        irr_lo = _eval_irr(p_lo)
        irr_hi = _eval_irr(p_hi)
        span = (
            abs((irr_hi or 0.0) - (irr_lo or 0.0))
            if (irr_lo is not None and irr_hi is not None)
            else 0.0
        )
        results.append({
            "factor": label,
            "field": field,
            "base_irr": base_irr,
            "low_irr": irr_lo,
            "high_irr": irr_hi,
            "span": span,
        })
    results.sort(key=lambda x: x["span"], reverse=True)
    return results


# ----------------------------------------------------------------------------
# CLI 输出辅助
# ----------------------------------------------------------------------------
def _fmt_wan(x: float) -> str:
    return f"{x:,.1f} 万元"


def _fmt_pct(x: Optional[float]) -> str:
    return f"{x * 100:.2f}%" if x is not None else "无解"


def _apply_province_preset(args) -> Optional[dict]:
    if not getattr(args, "province", None):
        return None
    preset = get_province_preset(args.province)
    if getattr(args, "capacity_tariff", 0.0) == 0.0 and preset.get("capacity_tariff", 0.0) > 0:
        args.capacity_tariff = preset["capacity_tariff"]
    if getattr(args, "capacity_comp_rate", 0.0) == 0.0 and preset.get("discharge_comp_rate", 0.0) > 0:
        args.capacity_comp_rate = preset["discharge_comp_rate"]
    if hasattr(args, "peak_duration") and args.peak_duration == DEFAULTS["peak_duration"]:
        args.peak_duration = preset.get("peak_duration_h", DEFAULTS["peak_duration"])
    if hasattr(args, "supply_demand_factor") and args.supply_demand_factor == DEFAULTS["supply_demand_factor"]:
        args.supply_demand_factor = preset.get("supply_demand_factor", 1.0)
    return preset


def _print_budget(b: dict):
    print("【投资预算】")
    print(f"  功率×时长      : {b['power_mw']:g} MW × {b['duration_h']:g} h = {b['energy_mwh']:g} MWh")
    print(f"  单位投资       : {b['unit_cost_yuan_per_wh']:.2f} 元/Wh（含 EPC）")
    print(f"  总投资 Capex   : {_fmt_wan(b['total_capex_wan'])}")
    print("  Capex 拆分:")
    names = ["电池包", "PCS/逆变器", "BOP(土建升压等)", "软成本"]
    for n, v in zip(names, b["breakdown_wan"].values()):
        pct = v / b["total_capex_wan"] * 100 if b["total_capex_wan"] else 0.0
        print(f"    - {n:<14}: {_fmt_wan(v)}  ({pct:.0f}%)")


def _print_lcos(r: dict):
    print("【LCOS】")
    print(f"  平准化储能成本 : {r['lcos_yuan_per_kwh']:.3f} 元/kWh（含充电电费与系统运行费）")
    print(f"  不含充电 LCOS  : {r['lcos_ex_charge_yuan_per_kwh']:.3f} 元/kWh（LCOE 口径）")
    print(f"  全生命周期折现放电 : {r['total_discharge_kwh']:,.0f} kWh")
    print(f"  期末残值现值   : {_fmt_wan(r['residual_wan'])}")


def _print_eval(args):
    preset = _apply_province_preset(args)
    if preset:
        print(f"【省份预设】 {preset['name']}（{preset['status_label']} · {preset['mechanism_label']}）")
        print(f"  说明: {preset['summary']}\n")

    b = investment_budget(args.power, args.duration, args.unit_cost)
    _print_budget(b)
    print()

    lc = lcos(
        b["energy_mwh"],
        b["total_capex_wan"],
        cycles=args.cycles,
        dod=args.dod,
        rte=args.rte,
        decay=args.decay,
        wacc=args.wacc,
        life=args.life,
        charge_price=args.charge_price,
        system_fee=args.system_fee,
        opex_fixed_rate=args.opex_fixed_rate,
        residual_rate=args.residual_rate,
        aug_year=args.aug_year,
        aug_cost_rate=args.aug_cost_rate,
    )
    _print_lcos(lc)
    print()

    arb = peak_valley_arbitrage(
        b["energy_mwh"],
        cycles=args.cycles,
        rte=args.rte,
        peak_price=args.peak_price,
        valley_price=args.charge_price,
        strategy_factor=args.strategy,
        dod=args.dod,
        decay=args.decay,
        year=1,
        system_fee=args.system_fee,
    )
    cap_kw = capacity_tariff_revenue(
        args.power,
        args.duration,
        capacity_tariff=args.capacity_tariff,
        peak_duration_h=args.peak_duration,
        supply_demand_factor=args.supply_demand_factor,
        assessment_factor=args.assessment_factor,
    )
    cap_kwh = capacity_compensation(
        b["energy_mwh"],
        cycles=args.cycles,
        dod=args.dod,
        comp_rate=args.capacity_comp_rate,
        rte=args.rte,
        decay=args.decay,
        year=1,
    )
    print("【首年收益分项】")
    print(
        f"  峰谷套利净收益 : {_fmt_wan(arb['annual_revenue_wan'])}  "
        f"(放 {args.peak_price:.2f} / 含费充 {arb['effective_charge_price']:.2f} 元/kWh)"
    )
    if args.capacity_tariff > 0:
        print(
            f"  容量电价收益   : {_fmt_wan(cap_kw['annual_revenue_wan'])}  "
            f"(名义 {cap_kw['nominal_tariff_yuan_per_kw_yr']:g} × 折算 {cap_kw['derate_factor']:.2f} "
            f"× 供需 {cap_kw['supply_demand_factor']:.2f} = 实得 {cap_kw['effective_tariff_yuan_per_kw_yr']:.1f} 元/kW·年)"
        )
    if args.capacity_comp_rate > 0 or args.capacity_tariff == 0:
        print(
            f"  放电量补偿     : {_fmt_wan(cap_kwh['annual_revenue_wan'])}  "
            f"(标准 {cap_kwh['comp_rate_yuan_per_kwh']:.3f} 元/kWh)"
        )
    print(f"  辅助服务       : {_fmt_wan(args.ancillary)}")
    print(f"  容量租赁/VPP   : {_fmt_wan(args.rental)}")
    print()

    flows = project_cashflow(
        b["energy_mwh"],
        b["total_capex_wan"],
        cycles=args.cycles,
        dod=args.dod,
        rte=args.rte,
        decay=args.decay,
        wacc=args.wacc,
        life=args.life,
        charge_price=args.charge_price,
        peak_price=args.peak_price,
        strategy_factor=args.strategy,
        capacity_comp_rate=args.capacity_comp_rate,
        ancillary=args.ancillary,
        rental=args.rental,
        opex_fixed_rate=args.opex_fixed_rate,
        residual_rate=args.residual_rate,
        aug_year=args.aug_year,
        aug_cost_rate=args.aug_cost_rate,
        system_fee=args.system_fee,
        power_mw=args.power,
        duration_h=args.duration,
        capacity_tariff=args.capacity_tariff,
        peak_duration_h=args.peak_duration,
        supply_demand_factor=args.supply_demand_factor,
        assessment_factor=args.assessment_factor,
    )
    at_flows = after_tax_cashflow(
        flows,
        b["total_capex_wan"],
        tax_rate=args.tax_rate,
        residual_rate=args.residual_rate,
        aug_year=args.aug_year,
        aug_cost_rate=args.aug_cost_rate,
    )
    eq_flows = equity_cashflow(
        flows,
        b["total_capex_wan"],
        debt_ratio=args.debt_ratio,
        debt_rate=args.debt_rate,
        debt_term=args.debt_term,
        tax_rate=args.tax_rate,
        residual_rate=args.residual_rate,
        aug_year=args.aug_year,
        aug_cost_rate=args.aug_cost_rate,
    )

    irr_pre = compute_irr(flows)
    irr_post = compute_irr(at_flows)
    irr_eq = compute_irr(eq_flows)
    pb = payback_period(flows)
    pbd = payback_period(flows, discounted=True, wacc=args.wacc)
    print("【投资回报】")
    print(f"  全投资税前 IRR : {_fmt_pct(irr_pre)}")
    print(f"  全投资税后 IRR : {_fmt_pct(irr_post)}  (所得税率 {args.tax_rate * 100:.0f}%)")
    print(
        f"  资本金税后 IRR : {_fmt_pct(irr_eq)}  "
        f"(贷款 {args.debt_ratio * 100:.0f}% @ {args.debt_rate * 100:.1f}% / {args.debt_term}年)"
    )
    print(f"  静态回收期     : {pb:.2f} 年" if pb is not None else "  静态回收期     : 无法回收")
    print(f"  折现回收期     : {pbd:.2f} 年" if pbd is not None else "  折现回收期     : 无法回收")

    if getattr(args, "sensitivity", False):
        print()
        _print_sensitivity(args)


def _print_sensitivity(args):
    rows = sensitivity_analysis(
        args.power,
        args.duration,
        unit_cost=args.unit_cost,
        cycles=args.cycles,
        dod=args.dod,
        rte=args.rte,
        decay=args.decay,
        wacc=args.wacc,
        life=args.life,
        charge_price=args.charge_price,
        system_fee=args.system_fee,
        peak_price=args.peak_price,
        strategy_factor=args.strategy,
        capacity_tariff=args.capacity_tariff,
        peak_duration_h=args.peak_duration,
        supply_demand_factor=args.supply_demand_factor,
        assessment_factor=args.assessment_factor,
        capacity_comp_rate=args.capacity_comp_rate,
        ancillary=args.ancillary,
        rental=args.rental,
        opex_fixed_rate=args.opex_fixed_rate,
        residual_rate=args.residual_rate,
        aug_year=args.aug_year,
        aug_cost_rate=args.aug_cost_rate,
    )
    base = rows[0]["base_irr"] if rows else None
    print(f"【单因素税前 IRR 敏感性】（基准 {_fmt_pct(base)}）")
    for r in rows:
        print(
            f"  - {r['factor']:<22}: 低={_fmt_pct(r['low_irr']):<8} | "
            f"高={_fmt_pct(r['high_irr']):<8} | 波动 {r['span'] * 100:.2f}pct"
        )


# ----------------------------------------------------------------------------
# CLI 入口
# ----------------------------------------------------------------------------
def _add_common(p: argparse.ArgumentParser):
    p.add_argument("--cycles", type=float, default=DEFAULTS["cycles"], help="年等效循环次数")
    p.add_argument("--dod", type=float, default=DEFAULTS["dod"], help="放电深度 (0~1)")
    p.add_argument("--rte", type=float, default=DEFAULTS["rte"], help="往返效率 AC-AC (0~1)")
    p.add_argument("--decay", type=float, default=DEFAULTS["decay"], help="年容量衰退率")
    p.add_argument("--wacc", type=float, default=DEFAULTS["wacc"], help="折现率 WACC")
    p.add_argument("--life", type=int, default=DEFAULTS["life"], help="项目寿命 (年)")
    p.add_argument("--charge-price", type=float, default=DEFAULTS["charge_price"], help="充电低谷电价 元/kWh")
    p.add_argument("--system-fee", type=float, default=DEFAULTS["system_fee"], help="充电端系统运行费 元/kWh")
    p.add_argument("--opex-fixed-rate", type=float, default=DEFAULTS["opex_fixed_rate"], help="固定运维占 Capex 比例/年")
    p.add_argument("--residual-rate", type=float, default=DEFAULTS["residual_rate"], help="残值占 Capex 比例")
    p.add_argument("--aug-year", type=int, default=DEFAULTS["aug_year"], help="中年增容年份 (0=无)")
    p.add_argument("--aug-cost-rate", type=float, default=DEFAULTS["aug_cost_rate"], help="增容成本占 Capex 比例")


def _add_eval_args(p: argparse.ArgumentParser):
    p.add_argument("--power", type=float, required=True, help="额定功率 MW")
    p.add_argument("--duration", type=float, required=True, help="放电时长 h")
    p.add_argument("--unit-cost", type=float, default=DEFAULTS["unit_cost"], help="含 EPC 单位投资 元/Wh")
    p.add_argument("--province", type=str, default=None, help="省份预设 id 或中文名，如 liaoning / 甘肃")
    _add_common(p)
    p.add_argument("--peak-price", type=float, default=DEFAULTS["peak_price"], help="放电高峰电价 元/kWh")
    p.add_argument("--strategy", type=float, default=DEFAULTS["strategy_factor"], help="策略系数")
    p.add_argument("--capacity-tariff", type=float, default=DEFAULTS["capacity_tariff"], help="容量电价/可靠容量补偿 元/kW·年")
    p.add_argument("--peak-duration", type=float, default=DEFAULTS["peak_duration"], help="省份顶峰折算基准时长 h (<=0 不折算)")
    p.add_argument("--supply-demand-factor", type=float, default=DEFAULTS["supply_demand_factor"], help="容量供需系数")
    p.add_argument("--assessment-factor", type=float, default=DEFAULTS["assessment_factor"], help="考核实得系数 (0~1)")
    p.add_argument("--capacity-comp-rate", type=float, default=DEFAULTS["capacity_comp_rate"], help="按放电量补偿 元/kWh")
    p.add_argument("--ancillary", type=float, default=DEFAULTS["ancillary"], help="辅助服务年收益 万元/年")
    p.add_argument("--rental", type=float, default=DEFAULTS["rental"], help="容量租赁/VPP 增值年收益 万元/年")
    p.add_argument("--tax-rate", type=float, default=DEFAULTS["tax_rate"], help="企业所得税率")
    p.add_argument("--debt-ratio", type=float, default=DEFAULTS["debt_ratio"], help="贷款比例 (0~1)")
    p.add_argument("--debt-rate", type=float, default=DEFAULTS["debt_rate"], help="贷款年利率")
    p.add_argument("--debt-term", type=int, default=DEFAULTS["debt_term"], help="贷款期限 (年)")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="电力储能投资预算与收益测算工具 (energy-storage-kb)")
    sub = p.add_subparsers(dest="cmd", required=True)

    pb = sub.add_parser("budget", help="投资预算")
    pb.add_argument("--power", type=float, required=True, help="功率 MW")
    pb.add_argument("--duration", type=float, required=True, help="时长 h")
    pb.add_argument("--unit-cost", type=float, default=DEFAULTS["unit_cost"], help="元/Wh")

    pl = sub.add_parser("lcos", help="LCOS 平准化储能成本")
    pl.add_argument("--power", type=float, required=True)
    pl.add_argument("--duration", type=float, required=True)
    pl.add_argument("--unit-cost", type=float, default=DEFAULTS["unit_cost"])
    _add_common(pl)

    pa = sub.add_parser("arbitrage", help="峰谷套利首年净收益")
    pa.add_argument("--power", type=float, required=True)
    pa.add_argument("--duration", type=float, required=True)
    pa.add_argument("--cycles", type=float, default=DEFAULTS["cycles"])
    pa.add_argument("--dod", type=float, default=DEFAULTS["dod"])
    pa.add_argument("--rte", type=float, default=DEFAULTS["rte"])
    pa.add_argument("--peak-price", type=float, default=DEFAULTS["peak_price"])
    pa.add_argument("--valley-price", type=float, default=DEFAULTS["charge_price"])
    pa.add_argument("--system-fee", type=float, default=DEFAULTS["system_fee"])
    pa.add_argument("--strategy", type=float, default=DEFAULTS["strategy_factor"])

    pc = sub.add_parser("capacity", help="容量收益（支持按容量电价与按放电量两种模式）")
    pc.add_argument("--power", type=float, required=True)
    pc.add_argument("--duration", type=float, required=True)
    pc.add_argument("--province", type=str, default=None, help="省份预设 id 或中文名")
    pc.add_argument("--capacity-tariff", type=float, default=DEFAULTS["capacity_tariff"], help="元/kW·年")
    pc.add_argument("--peak-duration", type=float, default=DEFAULTS["peak_duration"], help="顶峰折算时长 h")
    pc.add_argument("--supply-demand-factor", type=float, default=DEFAULTS["supply_demand_factor"])
    pc.add_argument("--assessment-factor", type=float, default=DEFAULTS["assessment_factor"])
    pc.add_argument("--cycles", type=float, default=DEFAULTS["cycles"])
    pc.add_argument("--dod", type=float, default=DEFAULTS["dod"])
    pc.add_argument("--rte", type=float, default=DEFAULTS["rte"])
    pc.add_argument("--comp-rate", dest="capacity_comp_rate", type=float, default=DEFAULTS["capacity_comp_rate"], help="元/kWh")

    pe = sub.add_parser("evaluate", help="一体化测算")
    _add_eval_args(pe)
    pe.add_argument("--sensitivity", action="store_true", help="附加输出单因素 IRR 敏感性分析")

    ps = sub.add_parser("sensitivity", help="单因素 IRR 敏感性分析")
    _add_eval_args(ps)

    sub.add_parser("provinces", help="列出内置 15 省容量电价/补偿标准")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "provinces":
        print(f"{'ID':<12} {'省份':<6} {'状态':<16} {'标准':<18} {'顶峰折算'}")
        print("-" * 72)
        for p in load_provinces():
            std = (
                f"{p['capacity_tariff']:g} 元/kW·年"
                if p["capacity_tariff"] > 0
                else (f"{p['discharge_comp_rate']:g} 元/kWh" if p["discharge_comp_rate"] > 0 else "待公布")
            )
            print(f"{p['id']:<12} {p['name']:<6} {p['status_label']:<16} {std:<18} {p['peak_duration_h']:g}h")
        return 0
    if args.cmd == "budget":
        _print_budget(investment_budget(args.power, args.duration, args.unit_cost))
    elif args.cmd == "lcos":
        b = investment_budget(args.power, args.duration, args.unit_cost)
        r = lcos(
            b["energy_mwh"],
            b["total_capex_wan"],
            cycles=args.cycles,
            dod=args.dod,
            rte=args.rte,
            decay=args.decay,
            wacc=args.wacc,
            life=args.life,
            charge_price=args.charge_price,
            system_fee=args.system_fee,
            opex_fixed_rate=args.opex_fixed_rate,
            residual_rate=args.residual_rate,
            aug_year=args.aug_year,
            aug_cost_rate=args.aug_cost_rate,
        )
        _print_budget(b)
        print()
        _print_lcos(r)
    elif args.cmd == "arbitrage":
        energy_mwh = args.power * args.duration
        r = peak_valley_arbitrage(
            energy_mwh,
            cycles=args.cycles,
            rte=args.rte,
            peak_price=args.peak_price,
            valley_price=args.valley_price,
            strategy_factor=args.strategy,
            dod=args.dod,
            system_fee=args.system_fee,
        )
        print(
            f"【峰谷套利首年净收益】 {_fmt_wan(r['annual_revenue_wan'])}  "
            f"(放 {args.peak_price:.2f} / 含费充 {r['effective_charge_price']:.2f} 元/kWh)"
        )
    elif args.cmd == "capacity":
        _apply_province_preset(args)
        if args.capacity_tariff > 0:
            r = capacity_tariff_revenue(
                args.power,
                args.duration,
                capacity_tariff=args.capacity_tariff,
                peak_duration_h=args.peak_duration,
                supply_demand_factor=args.supply_demand_factor,
                assessment_factor=args.assessment_factor,
            )
            print(
                f"【容量电价年收益】 {_fmt_wan(r['annual_revenue_wan'])}  "
                f"(名义 {r['nominal_tariff_yuan_per_kw_yr']:g} × 折算 {r['derate_factor']:.2f} "
                f"= 实得 {r['effective_tariff_yuan_per_kw_yr']:.1f} 元/kW·年)"
            )
        else:
            r = capacity_compensation(
                args.power * args.duration,
                cycles=args.cycles,
                dod=args.dod,
                comp_rate=args.capacity_comp_rate,
                rte=args.rte,
            )
            print(
                f"【放电量补偿首年收益】 {_fmt_wan(r['annual_revenue_wan'])}  "
                f"(补偿 {r['comp_rate_yuan_per_kwh']:.3f} 元/kWh)"
            )
    elif args.cmd == "evaluate":
        _print_eval(args)
    elif args.cmd == "sensitivity":
        _apply_province_preset(args)
        _print_sensitivity(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
