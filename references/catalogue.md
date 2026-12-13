# 跨课题复用文献与证据

将多个课题的已核记录收录到同一台机器上的 SQLite 文件。在检索前查已有证据，核读或修订后只更新本课题。数据库放在各课题交付目录之外，保留来源路径与摘录，论文文件仍在原位置。

从包含各课题的研究目录运行。将 `UNDERMIND_REVIEW_SKILL` 指向当前使用的技能根目录，将示例课题路径换为实际存放 `state.json` 的目录。

```bash
review="$UNDERMIND_REVIEW_SKILL/scripts/review.py"
catalogue="${UNDERMIND_PDF_ROOT:-$HOME/bigdata/文献}/reviews.sqlite3"
python3 "$review" index "课题甲/Research" "$catalogue"
python3 "$review" index "课题乙/Research" "$catalogue"
python3 "$review" find "$catalogue" "群舞"
python3 "$review" find "$catalogue" "10.1109/CVPR52733.2024.00754"
```

## 更新范围

- `index` 仅纳入 `screening=include` 且有可定位核读依据的论文。旧项目用台账中的主引版、阅读等级、位置与笔记。存在 `synthesis.json` 时先校验论断来源，涉及实验数值时同时核对 [experiments.json](experiment-evidence.md) 中的版本与结果。校验通过后按引用键记入相关论断、证据与论文间的关系。切换主引版本后，先前版本有明确阅读等级与定位的证据仍可检索。发现重复 JSON 键时纠正原文件后重试，失败不会覆盖上次索引。
- 按工作区、来源标识和 `review.json` 中的课题 ID 区分项目。旧课题缺 ID 时沿用来源标识。保持三者稳定，避免给同一课题重复建档。不同工作区的相同引用键分别保留。
- 结果中的 `indexed` 为当前收录的原键数，`changed` 为新增或变化的原键数，`retired` 为退出当前视图的记录数，`skipped` 为当前台账中跳过的条数。重复同步相同输入时变更数为零。每次同步以事务提交，失败时保留上轮结果。旧修订仍存于数据库，查询只返回活跃记录。

## 查询与复用

`find` 按 DOI 精确查询，或按关键词、引用键、版本 ID、SHA-256 摘要做不区分大小写的子串查询。每一组结果中的 `records` 保留各课题原键、版本、原文位置、证据及论断。只有规范化 DOI 相同、题名一致且已知作者相容的记录才合并展示。遇到 `needs_review=true`，按原课题分别核对冲突后再复用。

1. 先核对新课题的范围、论文身份、所引版本和证据适用条件。按新工作区确认原键并记录纳排理由。原课题的结论、阅读进度和文件回传授权均需针对新课题核对。
2. 复用本地文件时检查 `versions` 中的 `file_status`。值为 `verified` 表示查询时文件与索引中的 SHA-256 一致，PDF 同时通过首尾标记检查。旧台账无摘要时以建索引时的文件为准。其余状态可沿来源链接或同摘要记录查找可用副本。
3. 将核实后的版本按[版本登记](versions-and-gaps.md)关联到当前项目。使用该版本实际对应的页码、图表与论断条件。重新运行 `index` 后，其他项目就能检索到这次补充。
