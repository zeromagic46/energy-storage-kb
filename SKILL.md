---
name: energy-storage-kb
description: 电力储能领域知识库。当用户询问新型储能项目的经济性测算（LCOS/LCOE/IRR/容量配置/峰谷套利）、中国储能政策（容量电价、可靠容量补偿、136号文、114号文、623号文、1565号文、814号文）、电力市场参与（现货、辅助服务、两部制电价、虚拟电厂）或储能盈利模式与收益模型时使用本 skill。触发词：储能、LCOS、容量电价、可靠容量补偿、独立储能、峰谷套利、新型储能、IRR、容量补偿、辅助服务、虚拟电厂。
agent_created: true
---

# 电力储能知识库 (Energy Storage KB)

## Overview

本 skill 固化中国电力储能领域的核心知识与测算方法，覆盖两大模块：
1. **经济测算模型** —— LCOS / LCOE / IRR / 容量配置 / 峰谷套利，含公式、2026 下半年设备/EPC 典型参数与敏感性。
2. **政策与市场规则** —— 国家与 15 省容量电价/可靠容量补偿政策、清单制准入、电力市场参与机制、收益三维模型。
3. **可执行测算工具** —— `scripts/storage_calc.py`，输入项目参数即可直接算出投资预算、LCOS、收益分项、IRR 与回收期，避免每次手推公式。

目标是让 AI 助手在回答储能经济性、政策合规、项目收益测算类问题时，直接调用经过整理的领域知识，避免凭空编造参数或政策数字。

## When to Use

- 用户询问储能项目"划不划算""IRR 多少""几年回本"。
- 用户提到 LCOS、LCOE、平准化成本、容量配置测算、峰谷价差套利、系统运行费影响。
- 用户询问中国储能政策：强制配储取消、容量电价、可靠容量补偿、清单制管理、"十五五"新型储能实施方案、独立储能、共享储能、绿电直连、虚拟电厂。
- 用户询问电力市场：现货市场、辅助服务（调频/调峰/备用）、两部制电价、新能源消纳。
- 用户需要对比不同省份储能收益、不同技术路线（锂电/液流/压缩空气/重力）经济性。

## How to Use

### 步骤 1：判断问题归属

- 涉及**算钱/算回报** → 加载 `references/economic_models.md`。
- 涉及**政策/市场/盈利模式** → 加载 `references/policies_market.md`。
- 两者交叉（如"某省储能 IRR"）→ 先取政策标准，再套经济模型。

### 步骤 2：检索对应参考文档

用 Grep/Read 在 `references/` 下定位具体条目（如某省容量电价/可靠容量补偿标准、顶峰折算时长、LCOS 公式），而非全量读入，以节省上下文。文档内已按主题分节并附参数表。

### 步骤 3：组织回答

- 给出公式或政策数字时，**标注边界、年份与文件状态**（如"辽宁 2027 起试行可靠容量补偿 370 元/kW·年、按 8h 折算"、"山东 343 元/kW·年为 2026-11 二次征求意见稿"）。
- 涉及项目投资测算，向用户索要：规模（MW/MWh）、单位投资（区分仅设备价 vs 含 EPC 全投资）、年循环次数、当地峰谷/现货价差与系统运行费、容量电价标准及折算时长、WACC。
- 政策易过时，结尾提示"以省级发改委/能源局最新文件为准"。

### 步骤 4（可选）：直接跑测算工具

涉及具体项目的预算 / LCOS / 税前税后及资本金 IRR / 回收期 / 敏感性，运行 `scripts/storage_calc.py`（仅用 Python 3 标准库），无需手推公式：

```bash
# 查看 15 省容量电价/补偿预设
python scripts/storage_calc.py provinces

# 一体化测算（按省份自动代入容量电价与顶峰折算，含系统运行费与敏感性分析）
python scripts/storage_calc.py evaluate \
  --power 100 --duration 4 --unit-cost 0.90 \
  --province gansu --cycles 330 --rte 0.88 --wacc 0.07 \
  --peak-price 0.65 --charge-price 0.25 --system-fee 0.05 \
  --ancillary 1000 --sensitivity

# 单独算某项：budget / lcos / arbitrage / capacity / sensitivity（详见 --help）
```

也可作为模块导入：`from scripts.storage_calc import investment_budget, lcos, capacity_tariff_revenue, project_cashflow, after_tax_cashflow, equity_cashflow, compute_irr`。
默认参数取自 `references/economic_models.md` 的 2026H2 典型值，命令行可逐项覆盖。

## Resources

### data/
- `provinces.json` —— 15 省容量电价 / 可靠容量补偿 / 放电量补偿结构化配置（单一事实源）。

### references/
- `economic_models.md` —— LCOS/LCOE 公式与明细、2026H2 设备与 EPC 参数区间、敏感性瀑布、容量配置（容量电价 vs 放电量两种口径）、峰谷套利与系统运行费、IRR 标杆与敏感性。
- `policies_market.md` —— 国家政策时间线（至 2026-12，含 136/114/623/1565/814 号文）、15 省容量电价/可靠容量补偿标准表、现货/辅助服务/两部制电价机制、收益三维模型、概念速查。

### scripts/ & docs/
- `scripts/storage_calc.py` —— 储能投资测算 CLI/模块：预算、双口径 LCOS、峰谷套利、容量电价与放电补偿、税前/税后/资本金 IRR、回收期与单因素敏感性分析。
- `docs/index.html` —— 零依赖交互式 Web UI（支持直接双击本地打开或 GitHub Pages 部署）。
