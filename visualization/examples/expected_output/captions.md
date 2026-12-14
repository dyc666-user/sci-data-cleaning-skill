# 图注与替代文本

数据源 SHA256：`cb54bd1db3c30348495728d760a98e64acada362b6bdb512004a016be43f5e05`。缺失、去重和异常口径见 change_log.json。

## figure1_comparison

合成三组观测的分布与均值比较。箱线图显示中位数、四分位数与全部原始点；柱为均值，误差线为双侧 95% t 置信区间。

(A) box；字段：group, score。 各类别 n={"A": 5, "B": 6, "C": 6}。 显著性标记均有 p、方法和证据定位，详见映射文件。
(B) bar；字段：group, score。 各类别 n={"A": 5, "B": 6, "C": 6}。 柱为 mean；误差线为 two-sided 95% t CI of mean；基线为 0。

替代文本：(A) box；字段：group, score。 各类别 n={"A": 5, "B": 6, "C": 6}。 显著性标记均有 p、方法和证据定位，详见映射文件。 (B) bar；字段：group, score。 各类别 n={"A": 5, "B": 6, "C": 6}。 柱为 mean；误差线为 two-sided 95% t CI of mean；基线为 0。

## figure2_association

合成 biomarker 与 score 的散点关系。颜色和点形共同区分类别；关联不表示因果。

(A) scatter；字段：biomarker, score, group。 观测数 n=17。

替代文本：(A) scatter；字段：biomarker, score, group。 观测数 n=17。

## figure3_correlation

合成 score 与 biomarker 的 Pearson 相关矩阵。颜色与数值共同编码，色标固定为 -1 至 1。

(A) correlation；字段：score, biomarker。 观测数 n=18。 pearson 相关，色标固定 [-1,1]；相关不表示因果。

替代文本：(A) correlation；字段：score, biomarker。 观测数 n=18。 pearson 相关，色标固定 [-1,1]；相关不表示因果。
