# 多来源检索与查漏

## 先确定论文范围

关键词检索、按 DOI 复核与双向引文优先使用[多库检索命令](online-search.md)。Google 学术由本人打开查询链接，查看结果或导出题录。不得自动抓取学术结果页，不能把链接当作实际命中。进入其他学科库的网页检索时，按[Chrome 操作步骤](operations.md#用-chrome-检索与核对全文)执行下列查询。首次进入结果页后，核对站点实际采用的关键词和筛选条件。

- **新课题**。写下研究问题、对象、时间和纳排规则。默认在 Undermind 做深度检索，并在 Google Scholar 独立用关键词检索，再按课题选学科数据库。两路可并行查询；先将 Undermind 首轮全部结果按原排名导入台账、冻结快照，再登记其他来源的命中。这样能追溯哪些论文是各库共同发现的，哪些是新增的。若 Undermind 暂不可用，先在课题目录保存其他渠道已核实的逐页检索事件，继续阅读；恢复后再与真实工作区的首轮快照合账。在此之前把该来源列为待查。
- **固定清单**。用户说“只综述这些论文”时，跳过清单以外的关键词搜索、代表作发现和引文追溯。可按题名或 DOI 到出版社核对清单内的身份、版本与全文。若历史台账已扩检而本次只选其子集，用指定键集建立独立台账，复用已有的筛选、全文与证据定位，复核相对 PDF 路径，保留原台账。
- **续做已有项目**。复用原工作区、检索路径和 `state.json`。先看已查来源、词组、页次和待核项，从断点继续。老项目原来只处理既有清单且未要求扩展时，沿用原集合。用户明确要求扩检后，再开放固定范围。已冻结的首轮清单保留原值。更新已有深度检索时，连接支持 `since` 才按日期检查报告发布后新增的条目，保留起始日期、实际检索日期和页次。把新增结果记为单独的 `database` 事件，来源填 `Undermind`，按原键和 DOI 匹配后只筛新增或有疑义的论文。

## 发现候选

先从研究问题拆出“对象 × 要解决的问题”，各列常用词、旧称或缩写。以“地面移动机器人怎样在多人移动时保持取景构图”为例，区分地面与空中平台，摘要里再核对是否真的评价过拍摄效果。按实际站点支持的语法拆开查询，记录执行过的原词、日期、过滤条件和查看范围。

| 来源 | 实际操作与应留证据 |
| --- | --- |
| Undermind | 用自然语言描述拍摄对象、地面平台、取景目标与所需验证，沿用同一深度检索。保存工作区、检索路径、每条原键和相关性排名。 |
| Google Scholar | 提供独立查询链接，由本人用 `"robot cinematography" "ground robot"`，再以 `"autonomous filming" framing "mobile robot"` 补查另一种说法。核对结果页题名、作者、年份、出版社或 DOI 链接；保留查询 URL、查看日期、页次或名次范围。对典型论文查看“被引用次数”和“相关文章”；记录种子和实际查看范围。被引数随时间变化，缺失时留空。 |
| 学科库 | 工程与机器人方向可选 **IEEE Xplore**，视觉、人机交互与多媒体可选 **ACM Digital Library**。如在 IEEE Xplore 搜 `("robot cinematography" OR "autonomous filming") AND (framing OR composition)`，记录检索字段和实际筛选条件。在需要中文研究时选 **知网或万方**，分别试“自主摄影＋移动机器人”“智能跟拍＋构图”。跨学科检索可选 Scopus 或 Web of Science；研究依赖预印本时可查 arXiv 并核对正式版本。 |

已在 Scholar 实际检出，再去 IEEE 打开题录或下载全文，发现来源仍记 Scholar。只有在 IEEE 独立执行了检索，才另记 IEEE 的查询及命中。每条外部候选优先保存 DOI 或出版社、会议、机构仓储的稳定题录 URL；查询页链接、查询词和页次写入事件，保留各自出处。按研究问题的相关性筛选，期刊级别、年份、被引数可用于安排阅读次序。

**来源受限时。** 先使用当前可访问的正常入口。订阅内容可使用用户已登录的机构浏览器，认证与人机验证由用户本人完成。无法实时访问 Scholar 时，可接收用户从该结果页导出的 BibTeX、引用或题录清单；注明“用户提供”、原检索式、导出日期及能核实的覆盖范围。在项目目录保留原导出，根据 DOI、题名、作者逐条转成下方的事件 JSON。只有原始摘要或可核对的摘要页面能作为摘要证据。若只有二手转述或无法确认查询，标记“Scholar 待查”，登记原因并继续可用渠道。对部分取得的结果，仅登记已经核对的页，受限部分另记。只有已成功执行且实际无结果的查询才记零命中。

## 核查遗漏与停止

1. **代表作。** 取用户指定、学科库或其他可核实来源中的代表作，写明选择理由。调用 `lookup_references_by_metadata({workspace_id, reference_metadata: [titleOrDoi]})`，每条用完整 DOI 或带作者、年份的题名。按[连接说明](operations.md#连接到正确的论文集合)核对可用接口。与首轮快照核对，分别记录首轮已覆盖、范围内漏收、范围外和身份待核。若用首轮论文作种子，记录来源。
2. **同义词。** 用旧称、全称、缩写或中英文异名补查。Undermind 全库语义检索用 `search_papers(workspace_id, search_type="semantic", sample_abstract=...)`，把替代表达写成贴近论文摘要的两三句话。保留原查询和实际返回的键。
3. **引文。** 出现漏收分支、方法出处或后续验证缺口时，选相应种子。查方法出处用 `search_papers({workspace_id, search_type: "references", seed_papers: [key], sample_abstract})`，查后续引用则设 `search_type: "citations"`。两者都需提供贴近目标论文内容的 `sample_abstract`。在 Scholar 可由本人查看种子的“被引用”或“相关文章”，分别记录来源与点击路径。通过全文书目回溯也要登记种子、原文位置及核过的命中。先追一层，有明确缺口再向下一层延伸。
4. **合流与收束。** 按 DOI、题名和作者核对同一成果，另键、题名近似、元数据冲突或预印本与正式版关系不明时保留原记录并列待核。各来源候选按同一套标准送筛。若新增词组或引文只带来重复或范围外条目，且已解释已知缺口，可停止。写明实际查到的来源、页数或名次范围、追溯层数、未覆盖的来源及原因。需要人工评审的项目可在筛选名单、证据矩阵或主题提纲请用户复核；按用户选定的节点安排。

## 记录与续跑

先按[项目定位与记录](operations.md)同步首次检索的全部分页或既有快照。后续将所有来源的候选一起[分批筛选](operations.md#分批筛选)。从综述项目目录运行，`UNDERMIND_REVIEW_SKILL` 指向本仓库的技能目录。

```bash
scripts="${UNDERMIND_REVIEW_SKILL:-${CODEX_HOME:-$HOME/.codex}/skills/undermind-literature-review}/scripts"
python3 "$scripts/search_audit.py" state.json scope new-topic
python3 "$scripts/search_audit.py" state.json status
```

固定台账用 `scope fixed-list`。每一次实际查询保存为一个 JSON 事件。下面用虚构题录说明字段；实做时替换日期、来源和命中。将此示例存为 `scholar-page1.json`。

```json
{
  "id": "scholar-ground-framing-p1",
  "date": "2026-01-15",
  "method": "database",
  "provider": "Google Scholar",
  "query": "\"robot cinematography\" \"ground robot\"",
  "note": "范围示例：核对第 1 页第 1 至 10 条；查询 https://scholar.google.com/scholar?q=%22robot+cinematography%22+%22ground+robot%22",
  "outcome": "completed",
  "hits": [
    {"title": "Example Study of Ground Robot Framing", "doi": "10.5555/example.ground.framing", "authors": ["A. Example"], "rank": 3, "remote_pdf": null}
  ]
}
```

```bash
python3 "$scripts/search_audit.py" state.json record scholar-page1.json
python3 "$scripts/search_audit.py" state.json status
```

- 外部数据库查询用 `method: "database"`，`provider` 填实际来源，如 `Google Scholar`、`IEEE Xplore`。每个来源用各自的事件 ID、检索式和页次。每个外部命中保留题名、DOI 或稳定 URL、已知作者和来源内排名。有原始题录时可填出版年（`year`）、期刊或会议（`venue`）、原始摘要（`abstract`），据此说明筛选理由。缺少 DOI 可填 `"url": "https://example.org/papers/ground-framing"` 这类稳定题录地址，实做时替换。没有真实 Undermind 引用键时，省略 `cite_key`，由脚本生成以 `Ext` 开头的本地键；Undermind 的远端全文状态未知时用 `remote_pdf: null`。对已核实的平台键，保留其原键。平台全文查询或回填要先核实对应的 Undermind 原键。
- 代表作、同义词和种子引文分别使用 `seed`、`synonym`、`references` 和 `citations`；引文事件的 `anchor` 填已在台账核实的种子键。外库的“被引用”结果用 `method: "citations"`、该库的 `provider` 和种子 `anchor`，在 `note` 记下查看范围；“相关文章”用 `database` 事件注明种子与入口。
- 成功的零命中用 `"outcome":"completed","hits":[]`。来源不可用或验证未完成用 `"outcome":"unavailable","hits":[]`，在 `note` 记原因和继续位置。中断后可原样重交同一事件；追加一页、变更检索式或重试受限查询时新建 ID，关联原事件。
- 对 `needs_review` 核实身份后执行下面的命令。若确属独立论文，改用 `--distinct`；已固定集合只在用户明确放开范围时使用 `scope new-topic --reopen`。

```bash
python3 "$scripts/search_audit.py" state.json resolve EVENT_ID HIT_KEY --same-as KNOWN_KEY --reason '填写核实的 DOI、版本或题录依据'
```

用 `status` 中的 `baseline_keys` 回查首轮原键，`added_keys` 回查新增论文，事件保存每次发现的来源和排名。如能读到被引数，将非负整数填入该次命中的 `citation_count`，其观测日期取事件的 `date`。按 `status.providers` 查看各渠道登记的查询事件数、原始命中数、已匹配、新增和待核数量；Undermind 深度检索的首轮快照单独计数。报告分别给出首轮去重候选数（`counts.original`）、补查净增候选数（`counts.supplementary`）和补查新增中已纳入数（`counts.supplementary_included`）。跨渠道命中同篇会保留多处来源，只计一次增量。全文覆盖率另按[纳入组规则](operations.md#纳入论文的全文覆盖率)计算。
