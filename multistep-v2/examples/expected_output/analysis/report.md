# 统计分析与结果解读报告

本报告由 `analysis_results.json` 自动生成；数值以 JSON 为精确记录。

- 输入：input\example_data.csv
- SHA256：`cb54bd1db3c30348495728d760a98e64acada362b6bdb512004a016be43f5e05`
- 行数：输入 19；分析基表 18
- 字段单位：`{"score": "synthetic-unit", "biomarker": "synthetic-index"}`
- 缺失值按声明规则置为缺失；未填 0、未自动填补；IQR 异常点只标记。

## descriptive_by_group

观测核算：`{"input_rows": 18, "excluded_missing_by_group": 0, "note": "n/missing/invalid_numeric are reported separately for each group and numeric column"}`

分组：A

|字段|n|原缺失|无效数值|均值|SD|中位数|Q1|Q3|均值95%CI|IQR候选异常数|
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|
|score|5|1|0|10.74|0.853229|10.6|10.2|11.1|[9.68057606942785, 11.799423930572146]|0|
|biomarker|6|0|0|2.31667|0.318852|2.3|2.125|2.475|[1.9820519008554993, 2.6512814324778344]|0|

分组：B

|字段|n|原缺失|无效数值|均值|SD|中位数|Q1|Q3|均值95%CI|IQR候选异常数|
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|
|score|6|0|0|13.4167|0.633772|13.3|12.95|13.875|[12.75156397520915, 14.081769358124182]|0|
|biomarker|6|0|0|3.4|0.260768|3.35|3.225|3.55|[3.126340666091389, 3.6736593339086117]|0|

分组：C

|字段|n|原缺失|无效数值|均值|SD|中位数|Q1|Q3|均值95%CI|IQR候选异常数|
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|
|score|6|0|0|16.3333|1.88856|15.85|15.25|16.3|[14.351408996025635, 18.31525767064103]|1|
|biomarker|6|0|0|4.58333|0.73598|4.35|4.15|4.625|[3.810969615319743, 5.355697051346923]|1|

## three_group_comparison

观测核算：`{"input_rows": 18, "excluded_missing_group": 0, "excluded_unrequested_group": 0, "excluded_missing_outcome": 1, "excluded_invalid_outcome": 0, "analyzed_rows": 17}`

方法：welch_anova；设计：independent；组顺序：['A', 'B', 'C']。

检验：`{'statistic': 25.802084078314195, 'df_between': 2, 'df_within': 8.229120972888436, 'p': 0.0002850612422231716, 'statistic_name': 'F'}`
效应量：`{'name': 'eta squared (descriptive total-SQ decomposition)', 'estimate': 0.7905227377754672, 'ci': [0.7196335494752942, 0.9578770919672166], 'ci_method': 'stratified percentile bootstrap, 1000 resamples', 'note': 'Same eta-squared point estimate for classical and Welch ANOVA; Welch uses adjusted inference'}`

假设诊断：`{"normality_by_group": {"A": {"test": "Shapiro-Wilk", "status": "completed", "n": 5, "W": 0.9685736270572798, "p": 0.8660223275334071, "interpretation": "p>=alpha means not rejected, not proof of normality"}, "B": {"test": "Shapiro-Wilk", "status": "completed", "n": 6, "W": 0.9384328953623234, "p": 0.6465988705226959, "interpretation": "p>=alpha means not rejected, not proof of normality"}, "C": {"test": "Shapiro-Wilk", "status": "completed", "n": 6, "W": 0.7821937686181054, "p": 0.04040068997715769, "interpretation": "p>=alpha means not rejected, not proof of normality"}}, "variance": {"test": "Levene (median center)", "status": "completed", "statistic": 0.6886171368379461, "p": 0.5184998477600844, "interpretation": "Diagnostic only; default Welch inference is not selected by this p-value"}, "independence": "Must be established from study design; not testable from values alone"}`

事后比较：pairwise Welch t with Holm familywise correction

|组1|组2|差值/效应|原始 p|校正 p|95%CI|
|---|---|---:|---:|---:|---|
|A|B|-2.67667|0.000568178|0.00113636|NA|
|A|C|-5.59333|0.000294441|0.000883322|NA|
|B|C|-2.91667|0.0111959|0.0111959|NA|

解释：p 值衡量指定零模型下的不相容程度，不证明因果或实际重要性；结合效应量、区间、设计和测量单位判断。

真实渲染图：`E:\北化分赛\bohrium\research-multistep-v2\examples\work\pipeline\analysis\three_group_comparison.png`

## score_biomarker_correlation

观测核算：`{"input_rows": 18, "excluded_missing_rows": 1, "excluded_invalid_rows": 0, "analyzed_rows": 17}`

pearson：n=17，r=0.999178，95%CI=[0.9976576632783112, 0.9997115152351014]，p=2.66571e-22。
原缺失排除 1 行，非数值无效排除 0 行。相关不构成因果证据。

真实渲染图：`E:\北化分赛\bohrium\research-multistep-v2\examples\work\pipeline\analysis\score_biomarker_correlation.png`

