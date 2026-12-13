# 提交说明：research-stats —— 可复核的科研统计分析与结果解读 Skill

## 好任务

科研统计的主要风险不只是算错一个 p 值，而是缺失值被当成 0、重复记录放大样本量、三组数据误用两样本检验、以正态性 p 值机械选方法、只报 p 而没有效应量与区间，以及最终数字无法回到具体字段和代码复算。本题要求在同一固定输入上完成描述统计、推断统计、效应量、置信区间和结果解释，并覆盖缺失、异常候选、重复、统计假设、图形、代码和 SQLite 字段，正对应科研报告中最需要稳定消除的错误。

## 好作品

本作品提供一个 Agent 可调用的 Skill 和五个 Python 脚本：

1. `inspect_inputs.py` 只读画像 CSV/TSV/JSON 与 SQLite，记录 SHA256、schema、缺失/哨兵候选、IQR 异常候选和重复行。
2. `analyze.py` 由显式 `analysis_plan.json` 驱动，先应用声明的缺失与去重规则，再执行描述、独立/配对组比较、Pearson/Spearman、OLS、列联表和真实 PNG 渲染。默认独立两组 Welch t、多组 Welch ANOVA；诊断不用于机械切换方法。事后比较支持 Holm 和任务明确要求的 Tukey HSD。
3. 每个主要比较同时给效应量与区间，并记录方向、完整案例 n、Bootstrap seed、假设诊断和限制。报告中的均值、CI、p、效应量来自同一结构化 JSON。
4. `check_analysis.py` 在交付前重核行数、来源哈希、p/CI 合法域、效应量、事后校正、系数数量和图形存在性；`build_result.py` 强制 result.json 含原 output_contract 字段和 case_id，拒绝占位符及无限制说明的 partial。
5. `selftest.py` 提供可重复运行的合成单元测试。

调用顺序为：读取 task/case/字典与契约 → 输入画像 → 写 analysis_plan → 执行 → 自查 → 填写 output_contract 并交付。依赖为 Python 科学计算栈（NumPy、pandas、SciPy、Matplotlib），详见 requirements.txt；SQLite 使用标准库只读连接。适用边界、异常处理、计划格式和统计公式分别见 SKILL.md 与 references/。

方法设计参考了公开 MIT 统计 Skill 的原则（预设 Welch、诊断不等于假设成立、效应量与 p 绑定），其链接与差异在 references/methods.md 中注明；代码按本题契约重写，没有复制外部作品的正式答案。

## 好效果

本提交不声称平台对照成绩，正式 3 个案例与白板由平台运行。可核验的本地真实验证为：

- 8 项合成单元测试全部通过：Welch ANOVA 与 SciPy 原生 `f_oneway(equal_var=False)` 交叉一致，Welch t 与 SciPy 一致；配对对齐、回归系数、缺失/去重、Tukey/Holm、SQL 防写入和 SQLite 只读画像均通过。
- 一个明确标注的合成示例完成 19→18 行的声明式去重和缺失处理，依次生成分组描述、Welch ANOVA、Holm 事后比较、Pearson、OLS 和 3 张真实 PNG；一致性检查退出 0。提交包只保留文本示意输出，PNG 在实际运行目录生成。
- 失败路径有真实设计行为：零方差 Welch ANOVA、样本不足、配对重复单元、非 SELECT SQL、缺字段和占位符不会被静默改成成功结果。

这些记录只证明工具链按设计运行，不构成正式案例成绩。相对通用脚本的机制性改进是：把研究设计、缺失口径、检验、效应量、CI、图形和来源哈希绑定到同一个可复跑计划，并在输出前自动检查一致性与诚实状态。
