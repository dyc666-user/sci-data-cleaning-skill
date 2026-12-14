# Harbor 运行时契约与交付

## 输入与预算

事实来源为 `/input/case.json`、`/input/task.md`、原图、准确替换表、目标语言/字体要求和 `environment/resources.yaml`。Skill 挂载 `/skills/weekly-skill`，输入只读，中间文件 `/app/work`，最终结果 `/app/output`。

预算 64 次模型请求、900 秒、16384 tokens/响应。先盘点全部标签，再批量执行；优先 SVG 确定性编辑，模型重试需受控。尽早保存部分产物。

## 每案例交付

- 仅案例要求语言版本的实际图稿；可编辑 SVG 和真实 PNG（按契约）；
- label_map.json、逐标签 label_check.json、manifest.json；
- input inventory、排版计划、render/run/generation logs 与限制；
- result.json：case_id 和原 output_contract 全部字段，真实路径、状态和不确定性。

PNG 必须来自交付 SVG 的实际渲染。模型草稿不能替代 SVG 预览，也不能替代逐标签文本核对。

## 提交包限制

最多 50 个 UTF-8 文本文件，单文件 500KB，总计 2MB，无符号链接。允许 .md/.txt/.json/.py/.svg 等文本；png、pdf、docx、pptx 等不得进入提交包。运行时图像二进制不受此限。

根目录需 SKILL.md、SUBMISSION.md、GITHUB_URL.txt。示例只能使用合成/公开材料并明确标注，不交正式案例结果或预测成绩，不含凭据。

## 状态判定

success 要求全部必需语言图稿、标签核对、预览和契约字段完成。文字缺失、语言错误、字体缺字、非目标改变、预览未完成或排版未检查时必须按影响范围 partial/failed。
