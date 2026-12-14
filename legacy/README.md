# legacy 原始资料归档说明

本目录完整保留了改造前的所有原始文件，仅作参考与追溯，不参与新系统运行。新系统入口为项目根目录的 `app.py`，诊断核心为 `diagnosis.py`，知识库为 `data/fault_knowledge_base.json`。

| 文件 | 原用途 | 现状与去向 |
| --- | --- | --- |
| `main.py` | 旧版 Streamlit v3.0 界面：上传 Excel/CSV 后手动点击训练再诊断 | 被 `app.py` 取代；内置知识库免训练，自动加载 |
| `main_complete.py` | 旧版 v2.0 界面，与 `main.py` 功能重复 | 未迁移，重复界面已合并为单一界面 |
| `model.py` | 旧诊断模型 `NetworkTroubleshootingModel`：TF-IDF + difflib + Jaccard | 思路由 `diagnosis.py` 继承并重写：字符级 n-gram 解决中文分词失效，新增同义词扩展、术语加权与具体性抑制 |
| `launch.py` | 旧版启动辅助脚本 | 未迁移，直接使用 `streamlit run app.py` |
| `create_sample.py` | 生成示例数据脚本 | 未迁移，新知识库由 `scripts/build_kb.py` 生成 |
| `network_faults_database.csv` | 10 条示例故障数据 | 内容已吸收进新知识库，原文件留档 |
| `network_faults_database.xlsx` | 上述示例数据的 Excel 版本 | 同上 |
| `训练数据.xlsx` | 201 行原始训练数据（约 100 个场景，每场景含现象、原因、解决方案与分类总结） | 新知识库的主要素材来源：已提炼扩展为 15 类 68 个结构化案例；原文件中偏数据中心 / 运营商的高级主题仍可留待后续扩展 |
| `运行方法.txt` | 旧版启动说明 | 已过时，运行方式以根目录 `README.md` 为准 |

## 为什么保留

- 满足“重构不直接大删原始资料”的要求；
- `训练数据.xlsx` 仍是后续扩充知识库的素材库；
- 旧模型的失败经验（默认 `token_pattern` 对中文几乎不切词）促成了新引擎采用字符级 n-gram，具有参考价值。

如需查阅历史实现，直接阅读本目录文件即可；新代码不 import 本目录中的任何模块。
