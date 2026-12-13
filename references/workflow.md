# 从研究问题到可复核的学术稿

## 接手与建项

先将 `UNDERMIND_REVIEW_SKILL` 设为当前使用的技能目录。下列命令在文献目录运行，路径含空格时保留引号。

```bash
scripts="$UNDERMIND_REVIEW_SKILL/scripts"
python3 "$scripts/review.py" doctor
python3 "$scripts/review.py" status "$project"
```

`project` 指向实际放置 `state.json` 的目录。已有台账先核对项目身份、历史筛选、版本缺口和原稿。已有 V2 项目直接从未完成处继续。若目录暂时只读，仍可检查历史数据。查阅[跨课题索引](catalogue.md)，将命中结果作为线索，核实原文及本课题适用范围。

新项目先用一句话说明要解释的现象、对象和边界。已有平台项目时，用[项目定位步骤](operations.md)确认真实工作区和来源。按原工作区、来源定位已有 PDF 目录。将返回的 `project` 作为后续工作目录。

```bash
python3 "$scripts/review.py" init --question "$question" --workspace "$workspace_id" --source "$source_id"
```

省略工作区与来源时按问题生成目录名。随后在此目录运行 `ledger.py state.json sync` 即可关联工作区。带工作区和来源再次运行同题 `init` 时会查找文献根目录下已有的单层课题目录，唯一匹配时返回原路径和 `resumed: true`。多个匹配时指定确切目录。自定义目录和已解压的交付副本请直接指定原路径。已有台账可在 `init` 后加 `"$project"` 指定原目录。计划已存在时直接续做。每个研究目录保留一份有效计划。默认文体为[独立学术综述](formal-review.md) `review`。开题或论文章节选 `--purpose chapter`，面向研发选 `--purpose rd`。

新独立综述会写入 `formal_review`。默认 `min_references` 为 40，固定清单为 0（不额外设限，仍须有引文）。按用户明确要求用 `--min-references N` 指定。默认 `template` 为 `standard`。学校或期刊要求不同语种、标题或结构时用 `--template custom`，由审读者逐项对照模板，保留篇数和审读检查。此选项不安装 Word 模板。既有项目沿用原计划，旧稿不强加新字段。若明确要按新标准改写旧独立综述，保留原稿，在计划中增加 `"formal_review":{"template":"standard","min_references":40}` 后重新核稿。

建项时 `standard` 将[模板](formal-review.md)写入新工作稿，保留已有文件。助手使用[自动检索流程](automation.md)执行计划。若标准稿使用特殊标题，可在 `formal_review.section_roles` 用去编号后的精确标题映射 `intro`、`method`、`theme`、`discussion`、`conclusion`。英文题名单独成段。没有足够证据的子问题在对应问题对象写明 `evidence_gap`，并在稿件交代影响。

## 计划、检索与筛选

由助手补齐 `review.json`。保留生成的课题 ID，明确 `scope` 的对象、文献范围和时间。把纳入理由与排除理由写入 `inclusion`、`exclusion`。对每个可以独立核查的子问题，写明 `id`、`text` 和 `queries`。检索计划与实际查询记录分别保存。示意如下。

```json
{"id":"Q1","text":"多人交叉换位后，维持身份关联能否解释主体切换？","queries":["dance multi-person identity association","automatic cinematography subject selection"]}
```

- 目的性综述沿用 `purposeful`，说明为什么选择这些代表作，报告待筛数量。可在有明确限制的证据下形成有边界的判断。
- `--selection fixed` 对应固定清单。台账用 `scope fixed-list`，可留空 queries 数组。只核实清单内的题录和全文。
- `--selection systematic` 需要预先指定数据库、时段、检索式、纳排流程和质量评价依据，解决候选及身份待核项。台账用 `scope new-topic`，每个计划检索式都要有至少一条 `outcome=completed` 的真实事件，查询文本按规范化的空白和大小写核对。实际查询为零命中时也应记录。仅有访问受限事件、首轮排名文件或固定清单时，先补证。外部已有检索可根据原始记录按[检索事件格式](search-recall.md)补录真实来源、查询、日期和命中，不得为通过检查编造记录。保留排除理由。仍需独立审读检索覆盖范围和质量评价。

按[多来源检索](search-recall.md)获取数据。在课题目录保留 `search_results.json` 原始有序数组，用[台账命令](operations.md)分批导入和筛选。记录真实年度、排名和分数。续做时从原事件和候选差集出发，新增来源或新一轮查询另记事件。筛选时保存与子问题对应的具体理由。对同一成果多个版本、共享队列和不一致的题录分别核实。

## 精读与比较

在 [matrix.md](review-writing.md#建立证据矩阵) 中每篇纳入论文写一行，至少保留引用键、方法与条件、发现、局限和位置。对照原文检查研究设计、样本来源、参照标准、测量口径与不确定性。标明哪些限制由作者提出，哪些由综述者依据实验设计推断。每条主要结果都要能定位到相应版本，关键数值在矩阵中保留相同单位和写法。核实书目信息后生成 `references.json`。

先按问题比较，决定哪些研究相互补充、改变了假设、共用数据、结论相反或无法直接比较。明确区分“直接证明”“只适用于特定条件”“缺少独立检验”。如果一段文字只有论文名称与结果的排列，先写出该组研究共同回答的问题，再解释比较结果和限制。

在 `synthesis.json` 保留这些判断。以下结构为虚构示例，将字段替换为核读过的真实材料。关系的 `from` 和 `to` 为本课题的原始文献键。

```json
{
  "claims": [
    {
      "id": "C1",
      "question_id": "Q1",
      "text": "同一验证集上的身份关联得分提高了 2.5 分，但该实验只追踪已选定的主体。",
      "limits": "作者未评价何时应该切换到另一名主体。",
      "sources": [
        {"cite_key":"Li24","version_id":"legacy","basis":"fulltext","role":"support","locator":"表 3 行 2","page":6,"excerpt":"gain 2.5 points","values":["2.5"]}
      ]
    }
  ],
  "relations": [
    {"from":"Li24","to":"Yu25","kind":"contrast","note":"两者在相同数据上分别测量身份保持与主体选择。"}
  ]
}
```

1. 每项论断至少有一个 `support`，其他来源按实际作用标为 `limit` 或 `contradict`。支持不同句子的研究分别建项。关系中说明两项研究具体在哪一方面相互印证、可比或存在冲突。只有一篇相关研究时可留空关系数组。
2. 使用 `ledger.py state.json versions KEY` 返回的版本 ID。主引版可按阅读记录用 `fulltext` 或 `abstract`，后者正文写明“据摘要”。其他版本的局部补证使用 `excerpt` 并保存短摘录。引用本地文字型 PDF 的关键数据时，用从 1 开始的 PDF 页序 `page` 和逐字摘录 `excerpt` 核对。扫描件、HTML 或在线全文需复查原件，保存位置和摘录，省略无法自动验证的页序。本地 PDF 无文字层时，在 manual_reason 说明人工核对的方式和原因。
3. 给关键数值逐项登记 `values` 字符串，含百分号和适用单位，逐项核对分母与数值方向。在 [experiments.json](experiment-evidence.md) 中沿用论断 ID、文献键和版本，提供实验组、样本、条件、指标、基线和结果。同一实验的多项测量保留原组号。纯描述性数量可在论断写 `"kind":"description"`，保留可核摘录。脚本识别常见小数与百分比，整数、换算、置信区间的含义和未标记事实仍需独立审读。

## 撰写、审稿与交付

在 `draft.md` 写实际章节。开头提出研究对象和难题，依次展开比较，明确结论可以推广到哪里，最后从证据中引出尚待回答的问题。把 `{{claim:C1}}` 放在论断应出现的位置。程序会用该条正文和对应引文替换它。将过渡、定义和综合推断直接写在段落里，避免连排占位符。多篇论文在同一问题下给出不同结果时，明确解释可比条件和未解决的差异。学术章节中保留支撑论证所需的信息。

```bash
python3 "$scripts/review.py" check "$project"
```

有 `formal_review` 时查看 `unique_cited`、`blockers` 和 `warnings`。按正文和表格实引核算，检查同题文献、台账与书目、篇数、双语题名与摘要、章节和模板残留。对同题异作核实独立 DOI 和版本信息，改用对应的真实题名与版本，不能靠换键补数。确有同名独立成果缺 DOI 时，每条须保留不同稳定 HTTPS 来源，并按原键在 `formal_review.distinct_works` 分别记录实证理由。明确的数量冲突、未回应子问题须先处理。`audit` 表示审读记录，`check` 的 `publishable` 表示程序的定稿判定。`status` 不执行完整核验。导出前仍要回原文核对人名缩写、译名、出版版本、比较和推断。

核对 `coverage` 和 `unanswered`。有空缺时先补查或如实说明该问题证据不足。检查 `counts_to_review` 中的统计口径和 `needs_source_review` 返回的原文位置。页内匹配仅说明摘录能在该页找到，复核时还要检查它对应哪一行、哪个基线和哪个测量对象。

让独立审读者在没有作者预设结论的情况下核对本次稿件、证据和关键原文。可用独立上下文的审读任务；条件受限时另做一轮逐项反证复核，如实注明执行方式。核查最强反例、证据缺失、计算与推断、选文偏差和研究空白。记录发现与改动，存在影响结论的未决问题时退回相应步骤。审读工作由助手完成。根据实际审读结果写入 `review-audit.json`，包括：

- `digest` 取本次 check 返回的指纹，`reviewer` 为真实审读方式，`decision` 使用 `pass` 或 `revise`。
- `checked_claims` 按实际检查的编号列出全部在稿论断。`assessment` 包含 `synthesis`、`evidence`、`gap` 三段具体意见，分别说明研究间关系、证据覆盖范围和结论边界。
- 含 `formal_review` 的计划还要在 `assessment` 写入 `methods`（来源、选文、核读层次和偏差如何影响判断）和 `presentation`（双语和正文是否相符、是否按问题综合、结语是否回应引言、应用材料是否已分离，定制稿对照指定模板）。两项都需要记录审读依据，缺项将返回 `revise`。
- `unresolved` 是尚未解决的关键问题数组。内容变更后再次对照新稿和受影响的结论，更新审读记录。指纹用于检查前后版本一致性。

再次运行 check，确认审读状态为 pass，定稿缺项为空。按[发布步骤](publishing.md)交付，在原研究位置运行 index 供后续增量复用。

```bash
python3 "$scripts/review.py" publish "$project" "$delivery" --pdf
python3 "$scripts/review.py" index "$project"
```
