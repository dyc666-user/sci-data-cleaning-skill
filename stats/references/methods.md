# 统计方法、口径与解释边界

## 分析顺序

估计目标与分析单位先于软件命令。描述统计和原始数据图先于推断；缺失、重复、异常候选的处理口径先于样本量计算。脚本不会根据“哪个方法显著”选择方法。

方法原则参考 K-Dense-AI `scientific-agent-skills` 的 statistical-analysis Skill（MIT）：预设 Welch 推断、诊断不能被解释为假设成立、每个检验绑定效应量、关联不自动构成因果。来源：https://github.com/K-Dense-AI/scientific-agent-skills/tree/main/skills/statistical-analysis 。本作品脚本为本题契约独立实现，未复制其代码。

## 缺失、重复与异常

- 缺失：仅将 `missing_values` 和 `column_missing_values` 声明的字面量转为缺失；各分析使用所需变量的完整观测。描述统计按字段报告，相关为成对完整，回归为模型变量完整，配对比较还要求同一 subject 两条件齐全。
- 重复：默认不删。`exact` 对所有数据列去空格/小写归一后保留首条；`keys` 对声明主键同样处理后保留首条。所有删除记录 source_row。
- 异常：1.5 IQR 规则只生成候选定位，不自动删除或缩尾。参数模型对极端值敏感，应结合测量/录入证据；需要敏感性分析时另列计划，保留两套结果。
- 行号：CSV 的 source_row 从 2 开始（含表头）；SQLite 为读入结果的顺序定位，不能替代真实主键或 rowid。

## 描述统计

n 为该字段有效数值数；SD 为样本标准差（ddof=1）；Q1/Q3 为 pandas 线性分位数约定。均值 CI 使用

$$\bar{x}\pm t_{1-\alpha/2,n-1}s/\sqrt{n}.$$

它是均值的不确定性区间，不是个体参考范围。偏度采用 SciPy 的校正样本偏度；常量或 n 不足时留空。

## 独立两组

默认 Welch t，无需以 Levene 检验决定是否使用：

$$t=\frac{\bar{x}_1-\bar{x}_2}{\sqrt{s_1^2/n_1+s_2^2/n_2}},$$

自由度使用 Welch–Satterthwaite 公式；原始单位均值差及 t 区间与检验同方向（排序后的第一组减第二组）。

同时给 Hedges g：以两组 pooled SD 标准化均值差，并作小样本校正 $J=1-3/[4(n_1+n_2)-9]$。区间为正态近似，明确标注为 approximate；它不是 Welch 原始均值差区间的替代。

Student t 仅在计划明确要求 equal-variance 模型时使用。Mann–Whitney U 检验的是分布/随机优势相关零假设，不应自动称作中位数检验；报告 rank-biserial correlation $2U/(n_1n_2)-1$，CI 为组内分层 percentile bootstrap（1000 次）。秩方法也不解决依赖性或所有分布形状问题。

## 独立多组

默认 Welch ANOVA，权重 $w_i=n_i/s_i^2$，并输出调整后的 F、df1、df2 与 p。经典单因素 ANOVA 使用普通 F 和组内自由度。两者的 eta² 点估计均由原始总平方和分解

$$\eta^2=SS_{between}/SS_{total},$$

CI 为分层 percentile bootstrap；该 CI 方法随结果明确记录。Kruskal–Wallis 报告 epsilon² $=(H-k+1)/(N-k)$（负值截为 0）及同类 bootstrap CI。

事后比较只有计划声明 `posthoc` 才执行：Welch/经典 ANOVA 下 `posthoc=true` 对所有组对使用 Welch t + Holm familywise 校正；Kruskal–Wallis 下使用 Mann–Whitney U + Holm；经典 ANOVA 可显式设 `posthoc="tukey"` 使用 Tukey HSD 及其同时区间。原始和校正 p 同时保留，不能只挑显著组对。

## 配对两组

长表需 `subject`、条件和结局。先检查 subject-condition 不重复，再对齐并只保留两条件齐全者。paired t 对个体差值检验，原始单位 CI 为差值均值 t 区间；Cohen dz 为差值均值除以差值 SD，不能使用独立组 pooled SD。Wilcoxon 分支给中位配对差及描述区间，不声称实现 Hodges–Lehmann CI；需要该区间时应另用经过验证的实现。

## 正态性、方差和独立性

Shapiro-Wilk 仅对 3≤n≤5000 的非常量样本运行。p≥α 表示未拒绝，不证明正态；p<α 也不是机械换方法的命令。Levene 使用中位数中心化。回归检查残差而非原始结局的正态性。独立性、随机化、聚类和重复测量由研究设计确认，Shapiro/Levene/BP/Durbin-Watson 均不能证明独立性。

## 相关

Pearson r 度量线性关联，区间由 Fisher z 变换；Spearman ρ 度量单调秩关联，所给 Fisher 区间标为近似。两者均使用成对完整观测并记录排除数。散点图是必要证据，相关不证明因果；异常点、分群和范围限制可能主导结果。

## OLS 回归

设计矩阵含截距；系数、SE、t、p 和 CI 使用通常的同方差 OLS 公式，df=n-p-1。报告 R²、调整 R²、整体 F、残差 Shapiro、Breusch–Pagan LM、Durbin–Watson（仅描述）、设计矩阵条件数和 VIF。发现异方差时不能把普通 SE 当作稳健 SE；本引擎不静默替换为 HC3。共线、错设函数形式、聚类和混杂需结合任务另行处理。预测或因果解释超出默认关联口径时必须写明额外假设。

## 列联表

Pearson 卡方不使用 Yates 校正，报告期望计数最小值和 <5 的单元数、Cramer V。稀疏表需精确/Monte Carlo 方法或合并且有科学依据的类别。本引擎未实现 Cramer V 的 CI，结果中明确保留限制。

## 结果表述

- 先效应和精度，再 p；p 不衡量效应大小、假设为真的概率或结果可重复概率。
- “未拒绝”不等于等效；等效性检验需预设界值。
- CI 与检验方向、α、完整案例 n 一致；Bootstrap 区间注明方法与重抽次数。
- 完整 UCI 快照上的 p/CI 需要抽样模型或随机化解释；有限总体描述不自动升级为外部总体结论。
