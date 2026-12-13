# 统计分析与结果解读报告

本报告由 `analysis_results.json` 自动生成；数值以 JSON 为精确记录。

- 输入：examples\example_data.csv
- SHA256：`cb54bd1db3c30348495728d760a98e64acada362b6bdb512004a016be43f5e05`
- 行数：输入 19；分析基表 18
- 字段单位：`{"score": "synthetic-unit", "biomarker": "synthetic-index"}`
- 缺失值按声明规则置为缺失；未填 0、未自动填补；IQR 异常点只标记。

## descriptive

分组：A

|字段|n|缺失|均值|SD|中位数|Q1|Q3|均值95%CI|IQR候选异常数|
|---|---:|---:|---:|---:|---:|---:|---:|---|---:|
|score|5|1|10.74|0.853229|10.6|10.2|11.1|[9.68057606942785, 11.799423930572146]|0|
|biomarker|6|0|2.31667|0.318852|2.3|2.125|2.475|[1.9820519008554993, 2.6512814324778344]|0|

分组：B

|字段|n|缺失|均值|SD|中位数|Q1|Q3|均值95%CI|IQR候选异常数|
|---|---:|---:|---:|---:|---:|---:|---:|---|---:|
|score|6|0|13.4167|0.633772|13.3|12.95|13.875|[12.75156397520915, 14.081769358124182]|0|
|biomarker|6|0|3.4|0.260768|3.35|3.225|3.55|[3.126340666091389, 3.6736593339086117]|0|

分组：C

|字段|n|缺失|均值|SD|中位数|Q1|Q3|均值95%CI|IQR候选异常数|
|---|---:|---:|---:|---:|---:|---:|---:|---|---:|
|score|6|0|16.3333|1.88856|15.85|15.25|16.3|[14.351408996025635, 18.31525767064103]|1|
|biomarker|6|0|4.58333|0.73598|4.35|4.15|4.625|[3.810969615319743, 5.355697051346923]|1|

## group_comparison

方法：welch_anova；设计：independent；组顺序：['A', 'B', 'C']。

检验：`{'statistic': 25.802084078314195, 'df_between': 2, 'df_within': 8.229120972888436, 'p': 0.0002850612422231716, 'statistic_name': 'F'}`
效应量：`{'name': 'eta squared (descriptive total-SQ decomposition)', 'estimate': 0.7905227377754672, 'ci': [0.7276301514873994, 0.9550408227056715], 'ci_method': 'stratified percentile bootstrap, 1000 resamples', 'note': 'Same eta-squared point estimate for classical and Welch ANOVA; Welch uses adjusted inference'}`

假设诊断：`{"normality_by_group": {"A": {"test": "Shapiro-Wilk", "status": "completed", "n": 5, "W": 0.9685736270572798, "p": 0.8660223275334071, "interpretation": "p>=alpha means not rejected, not proof of normality"}, "B": {"test": "Shapiro-Wilk", "status": "completed", "n": 6, "W": 0.9384328953623234, "p": 0.6465988705226959, "interpretation": "p>=alpha means not rejected, not proof of normality"}, "C": {"test": "Shapiro-Wilk", "status": "completed", "n": 6, "W": 0.7821937686181054, "p": 0.04040068997715769, "interpretation": "p>=alpha means not rejected, not proof of normality"}}, "variance": {"test": "Levene (median center)", "status": "completed", "statistic": 0.6886171368379461, "p": 0.5184998477600844, "interpretation": "Diagnostic only; default Welch inference is not selected by this p-value"}, "independence": "Must be established from study design; not testable from values alone"}`

事后比较：pairwise Welch t with Holm familywise correction

|组1|组2|差值/效应|原始 p|校正 p|95%CI|
|---|---|---:|---:|---:|---|
|A|B|-2.67667|0.000568178|0.00113636|NA|
|A|C|-5.59333|0.000294441|0.000883322|NA|
|B|C|-2.91667|0.0111959|0.0111959|NA|

解释：p 值衡量指定零模型下的不相容程度，不证明因果或实际重要性；结合效应量、区间、设计和测量单位判断。

真实渲染图：`examples\expected_output\group_comparison.png`

## association

pearson：n=17，r=0.999178，95%CI=[0.9976576632783112, 0.9997115152351014]，p=2.66571e-22。
成对完整观测排除 1 行。相关不构成因果证据。

真实渲染图：`examples\expected_output\association.png`

## regression

OLS：n=17，R²=0.998356，调整 R²=0.998247。

|项|估计|SE|t|p|95%CI|
|---|---:|---:|---:|---:|---|
|(Intercept)|5.11061|0.0933863|54.7255|1.09442e-18|[4.911564810220691, 5.30966132828995]|
|biomarker|2.45058|0.0256746|95.4478|2.66571e-22|[2.395859020859372, 2.5053071788930574]|

诊断：`{"residual_normality": {"test": "Shapiro-Wilk", "status": "completed", "n": 17, "W": 0.9730293866062067, "p": 0.8690117816051539, "interpretation": "p>=alpha means not rejected, not proof of normality"}, "breusch_pagan": {"LM": 6.405149025142876, "df": 1, "p": 0.011378987522194085}, "durbin_watson_descriptive": 2.494447306722981, "condition_number": 13.734171607182267, "vif": {"biomarker": 1.0}, "independence": "Residual diagnostics do not establish independence or causal identification"}`

真实渲染图：`examples\expected_output\regression.png`

