# 复现方法

## 阅读报告和重绘公开图表

用浏览器打开 `docs/index.html`。网页图表仅依赖静态文件。

在 Python 3.12 环境安装 `requirements.txt` 后，从项目根目录运行：

```text
python src/render_public_figures.py
```

系统需要可用的中文字体。必要时加 `--font <字体文件路径>` 指定，例如 Noto Sans CJK SC。脚本读取 `docs/assets/figure-data.json` 并生成 PNG。

## 从原始数据复现分析

使用独立的 MySQL 8.4 实例或数据库 `olist_strategy`，并在根目录用 `.env.example` 填写本机配置。把符合本项目来源的原始九表 ZIP 自行放在本地根目录，命名为 `archive (1).zip`。导入脚本会核对该版本的 SHA-256。若当前下载包字节不同，导入会中止。外层 ZIP 一样与否不能仅凭文件名判断。

```text
python -m pip install -r requirements.txt
python -m src.build_phase1 --output-dir data/processed/phase1_accepted
python -m src.build_phase2
python -m src.build_phase3
python -m src.build_phase3 --risk-revision-only
```

`sql/06_order_snapshot.sql` 按时点限制已可见成交、交运和评价。商家分层及历史验证配置在 `config/`。以下命令回放已经使用过的 2018-06-01 历史窗口，使用上面生成的前序分析结果与图表。输出目录应为空。

```text
python -m src.build_phase4 --freeze-only --output-dir tmp/holdout-reference
python -m src.build_phase4 --output-dir data/processed/phase4 --figures-dir reports/figures/phase4 --freeze-reference tmp/holdout-reference/decision_freeze.json
```

公开目录仅提供复现所需的代码和图表汇总输入。原始数据库未在公开版整理时重跑。原始 CSV、原始 ZIP、逐商家结果与 Power BI 项目均保留在本地。
