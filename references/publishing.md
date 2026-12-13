# 交付与续写

通过 [V2 主流程](../SKILL.md) 的核查与独立审读后，用当前稿的项目目录发布。该目录包含研究计划 `review.json`、台账 `state.json`、论断 `synthesis.json`、工作稿 `draft.md`、矩阵 `matrix.md`、书目 `references.json` 和审读记录 `review-audit.json`。仅需复核旧版稿件时，使用[原版 Word 导出与验收](review-writing.md#导出并验收-ieee-word-稿)。每次指定一个新的输出目录名，便于保留以前的交付。

```bash
python3 "$UNDERMIND_REVIEW_SKILL/scripts/review.py" publish ./Research ./综述交付
```

以上命令生成完整本地归档，其中包含台账、工作区标识、筛选理由及本地论文。标为 `local_only` 的全文在本地归档时有提示。回传状态不能用来推断对外分享范围。

仅需对外提供成稿时，用新目录执行下列命令。

```bash
python3 "$UNDERMIND_REVIEW_SKILL/scripts/review.py" publish ./Research ./分享稿 --share
```

分享目录和 ZIP 仅含 Word 与可选的成稿 PDF。分享时会检查 Word 外部链接，遇到文件路径、非 HTTP(S) 或带用户信息的链接会停止。正文、书目、隐藏引用键和网页地址会保留，仍需人工检查是否适合公开。分享稿不能用于还原工作目录。

独立综述在环境支持时一并生成 PDF，在命令末尾加 `--pdf`。Excel 需要 `openpyxl`，打包论文需要 Poppler 的 `pdfinfo`，成稿 PDF 另需 LibreOffice。若环境限制桌面进程通信，程序会尝试用同一套 LibreOffice 自带的渲染库转换。PDF 页数须可读取。带 `--pdf` 的发布若转换失败，排查安装与输出目录后重试。

## 检查交付

- 打开 `01_文献综述.docx`，查看标题、分页、表格和文后链接。独立综述与章节均应用学术排版。若已生成同名 PDF，逐页核对图文与字体。
- 独立综述的本地归档含 `01_文献综述.md`，与 Word 从同一稿件按首次引用顺序编号并生成书目。核对引文与文末序号。此文件用于阅读，改稿仍使用工作稿。手册、练习和学习包另置于交付目录之外，按需单独交付。
- 打开 `02_文献证据矩阵.xlsx`。第一张表保留逐篇矩阵中的论据、适用范围和原文定位。第二张表由 `experiments.json` 复算，按结论和实验组显示样本、条件、基线、结果及各报告的来源。缺少结构化对照时表内注明记录范围。旧稿中的表格数据需要先核对和补录，才可据此统计独立实验。第三张表保留检索和筛选记录；存在 `search_results.json` 时，优先使用该快照的原始排名与平台记录，再列出后续新增的论文。
- 从 `Papers/论文索引.md` 检查已纳入论文的主引版本、其他取得的版本及来源链接。只有纳入且已登记的本地 PDF 才随包交付。可重复访问的同一份文件按内容去重。台账中的路径按解压后的目录重写，原项目保留原有路径。登记文件缺失时，阅读说明中列出待复核项。文件校验失败时先补正材料。
- 检查 `README.md` 的数量与提示。程序先生成临时目录和压缩包，验证完成后发布为交付目录及同级同名 `.zip`。如目标已存在，请使用新目录名称。

## 从完整本地 ZIP 恢复

完整解压并保留 `Research/` 与 `Papers/` 的相对位置。续写时使用 `Research/draft.md` 及其配套证据文件。核对已导出的 Word 时使用 `Research/manuscript.md`，该稿展开了论断并保留原始引用键。以下命令从解压后的交付目录执行。

```bash
python3 "$UNDERMIND_REVIEW_SKILL/scripts/ledger.py" Research/state.json status
python3 "$UNDERMIND_REVIEW_SKILL/scripts/review.py" check Research
python3 "$UNDERMIND_REVIEW_SKILL/scripts/export_word.py" Research/manuscript.md Research/references.json Research/matrix.md --strict-text --check-docx 01_文献综述.docx
```

发布过程仅生成本地文件。按用户指定的交付位置保存最终材料，并提供实际可打开的成稿和资料包链接。
