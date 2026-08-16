# energy-storage-kb · 电力储能领域知识库 Skill

面向中国电力市场的储能领域知识库，打包成 [Claude Skill](https://docs.claude.com/en/docs/agents-and-tools/agent-skills/overview) 格式。
覆盖储能项目经济性测算（LCOS / LCOE / IRR / 容量配置 / 峰谷套利）、中国储能政策（容量电价、容量补偿、136号文、114号文）、
电力市场参与机制（现货、辅助服务、两部制电价），并附一个可直接运行的测算脚本。

配套的电价分析与充放电策略测算工具见 [energy-storage-price-arbitrage](https://github.com/zeromagic46/energy-storage-price-arbitrage)。

---

## ⚠️ 免责声明

**本知识库仅供学习与研究参考，不构成投资建议、财务建议或法律建议。**

- 政策数字**时效性极强**，各省标准每年调整、退坡频繁。本库最后核对于 **2026-08-14**，
  引用任何具体标准前，请以**省级发改委 / 能源局最新官方文件**为准。
- 标注 ⚠️ 的条目表示公开来源之间存在冲突或已知退坡，**不建议直接引用**。
- 经济性参数（单位投资、循环寿命、WACC 等）为行业典型区间，具体项目差异可能很大。
- 实际投资决策请咨询具备资质的专业机构，并以尽职调查结果为准。
- 作者不对使用本库信息导致的任何损失承担责任。

---

## 内容结构

```
SKILL.md                      Skill 入口：何时触发、如何使用
references/
  economic_models.md          LCOS/LCOE 公式与明细、典型参数区间、敏感性瀑布、
                              容量配置、峰谷套利、IRR 标杆
  policies_market.md          国家政策脉络、各省容量补偿标准、现货/辅助服务/
                              两部制电价机制、收益三维模型、概念速查
scripts/
  storage_calc.py             投资测算 CLI/模块：投资预算(Capex拆分)、LCOS(折现)、
                              峰谷套利收益、容量补偿收益、IRR 与回收期
docs/
  政策核对记录.md              每次政策数据核对的结果与差异追溯
```

## 直接使用测算脚本（不依赖 Claude）

`scripts/storage_calc.py` 是独立的 Python 脚本，只用标准库，可单独运行：

```bash
# 投资预算
python scripts/storage_calc.py budget --power 100 --duration 4 --unit-cost 0.85

# 一体化测算：预算 + LCOS + 收益分项 + IRR + 回收期
python scripts/storage_calc.py evaluate \
  --power 100 --duration 4 --unit-cost 0.85 \
  --cycles 330 --rte 0.90 --wacc 0.07 \
  --peak-price 0.45 --charge-price 0.25 \
  --capacity-comp-rate 0.28 --ancillary 2000

# 单项测算：lcos / arbitrage / capacity
python scripts/storage_calc.py lcos --help
```

> 上例的 `--capacity-comp-rate 0.28` 取内蒙古 2026 年放电量补偿标准，仅作演示。
> 实际测算请代入项目所在省的当期标准（见 `references/policies_market.md`）。
> 脚本该参数默认值为 `0`，不会替你假设任何补偿收益。

也可作为模块导入：

```python
from scripts.storage_calc import investment_budget, lcos, project_cashflow, compute_irr# energy-storage-kb · 电力储能领域知识库 Skill

面向中国电力市场的储能领域知识库，打包成 [Claude Skill](https://docs.claude.com/en/docs/agents-and-tools/agent-skills/overview) 格式。
覆盖储能项目经济性测算（LCOS / LCOE / IRR / 容量配置 / 峰谷套利）、中国储能政策（容量电价、容量补偿、136号文、114号文）、
电力市场参与机制（现货、辅助服务、两部制电价），并附一个可直接运行的测算脚本。

配套的电价分析与充放电策略测算工具见 [energy-storage-price-arbitrage](https://github.com/zeromagic46/energy-storage-price-arbitrage)。

---

## ⚠️ 免责声明

**本知识库仅供学习与研究参考，不构成投资建议、财务建议或法律建议。**

- 政策数字**时效性极强**，各省标准每年调整、退坡频繁。本库最后核对于 **2026-08-16**，
  引用任何具体标准前，请以**省级发改委 / 能源局最新官方文件**为准。
- 标注 ⚠️ 的条目表示公开来源之间存在冲突或已知退坡，**不建议直接引用**。
- 经济性参数（单位投资、循环寿命、WACC 等）为行业典型区间，具体项目差异可能很大。
- 实际投资决策请咨询具备资质的专业机构，并以尽职调查结果为准。
- 作者不对使用本库信息导致的任何损失承担责任。

---

## 内容结构

```
SKILL.md                      Skill 入口：何时触发、如何使用
references/
  economic_models.md          LCOS/LCOE 公式与明细、典型参数区间、敏感性瀑布、
                              容量配置、峰谷套利、IRR 标杆
  policies_market.md          国家政策脉络、各省容量补偿标准、现货/辅助服务/
                              两部制电价机制、收益三维模型、概念速查
scripts/
  storage_calc.py             投资测算 CLI/模块：投资预算(Capex拆分)、LCOS(折现)、
                              峰谷套利收益、容量补偿收益、IRR 与回收期
docs/
  政策核对记录.md              每次政策数据核对的结果与差异追溯
```

## 直接使用测算脚本（不依赖 Claude）

`scripts/storage_calc.py` 是独立的 Python 脚本，只用标准库，可单独运行：

```bash
# 投资预算
python scripts/storage_calc.py budget --power 100 --duration 4 --unit-cost 0.85

# 一体化测算：预算 + LCOS + 收益分项 + IRR + 回收期
python scripts/storage_calc.py evaluate \
  --power 100 --duration 4 --unit-cost 0.85 \
  --cycles 330 --rte 0.90 --wacc 0.07 \
  --peak-price 0.45 --charge-price 0.25 \
  --capacity-comp-rate 0.28 --ancillary 2000

# 单项测算：lcos / arbitrage / capacity
python scripts/storage_calc.py lcos --help
```

> 上例的 `--capacity-comp-rate 0.28` 取内蒙古 2026 年放电量补偿标准，仅作演示。
> 实际测算请代入项目所在省的当期标准（见 `references/policies_market.md`）。
> 脚本该参数默认值为 `0`，不会替你假设任何补偿收益。

也可作为模块导入：

```python
from scripts.storage_calc import investment_budget, lcos, project_cashflow, compute_irr
```

默认参数取自 `references/economic_models.md` 的行业典型值，命令行可逐项覆盖。

## 作为 Claude Skill 使用

把整个目录放进 Claude 的 skills 目录即可（Claude Code 为 `~/.claude/skills/`，
Cowork 可在设置里添加）。触发词：储能、LCOS、容量电价、独立储能、峰谷套利、新型储能、IRR、容量补偿、辅助服务。

## 数据来源与核对

- **国家级政策文件**：均附发改委官网原文链接，可逐条核对
- **地方标准**：依据公开报道交叉验证，单一来源支持的标注 ⚠️
- 每次核对的差异与依据记录在 [docs/政策核对记录.md](docs/政策核对记录.md)

发现数据过时或有误，欢迎提 Issue 或 PR —— 请附上省级主管部门的原文链接。

## License

代码与文档基于 [MIT License](LICENSE) 开源。

政策原文本身属于公开政府文件；本库中的整理、归纳与表述为二次创作，转载请注明出处。
若发现某段内容与第三方研究报告表述雷同、涉及版权问题，请提 Issue，会及时修改或注明来源。

```

默认参数取自 `references/economic_models.md` 的行业典型值，命令行可逐项覆盖。

## 作为 Claude Skill 使用

把整个目录放进 Claude 的 skills 目录即可（Claude Code 为 `~/.claude/skills/`，
Cowork 可在设置里添加）。触发词：储能、LCOS、容量电价、独立储能、峰谷套利、新型储能、IRR、容量补偿、辅助服务。

## 数据来源与核对

- **国家级政策文件**：均附发改委官网原文链接，可逐条核对
- **地方标准**：依据公开报道交叉验证，单一来源支持的标注 ⚠️
- 每次核对的差异与依据记录在 [docs/政策核对记录.md](docs/政策核对记录.md)

发现数据过时或有误，欢迎提 Issue 或 PR —— 请附上省级主管部门的原文链接。

## License

代码与文档基于 [MIT License](LICENSE) 开源。

政策原文本身属于公开政府文件；本库中的整理、归纳与表述为二次创作，转载请注明出处。
若发现某段内容与第三方研究报告表述雷同、涉及版权问题，请提 Issue，会及时修改或注明来源。
