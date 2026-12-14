# 项目定位、全文和断点

## 连接到正确的论文集合

先核对课题目录的 `state.json`、已有检索快照和当前任务范围。离线整理或撰写已有材料可以直接从本地继续。需要在线操作时，查看当前会话暴露的 Undermind 工具和参数，选定一个连接。先调用 `get_orientation({})`，再用 `list_workspaces({})` 核对工作区 UUID。一个工作区可含多次检索和多个文件夹，把项目链接的 `?path=` 解码成完整路径并与实际对象核对。续做时同时比对台账的 `workspace_id` 和 `source`。外部文献可用本地键处理，访问平台前须先核实该工作区的真实引用键。

下表使用当前连接的短名。历史连接可能提供 `papers_only`、`get_paper_info`、`lookup_papers_by_metadata` 和 `read_pdfs`。仅在实际声明这些入口时按其参数调用，例如旧版全文问题数组叫 `papers`。遇到功能缺失或连接中断，先记录当前路径、页次和已取得的结果，继续处理已有材料。恢复后先查原任务，避免重复提交检索或上传。

| 情形 | 调用与完成条件 |
| --- | --- |
| 已有深度检索 | `inspect_deep_searches` 给出 `workspace_id` 和 `names: []` 列出检索；用返回的完整路径消除同名歧义。运行中的检索通过 `names: [path], status_only: true` 跟踪；已有成功结果直接取用。 |
| 新检索 | 确认尚无可复用的同题检索后，用 `launch_deep_search` 提交 `workspace_id, goal`，按需给出 `name, folder_path`。在 `goal` 用完整自然语言描述研究对象、问题和真实约束。保存返回的路径和进度。 |
| 导入全部结果 | 调用 `inspect_deep_searches({workspace_id, names: [path], references_only: true, detail_level: "compact", limit: 50, offset: 0})`。用实际返回行数递增 offset，`standard` 每页最多 20 条。保持默认相关性顺序，核对首末名次、总数及键的唯一性。若遇短页、重复页或截断且未达到已知总数，先补齐再冻结首轮。 |
| 新课题首轮导入完成 | 冻结 Undermind 首轮候选，按[多来源检索与查漏](search-recall.md)登记 Google 学术、学科数据库、同义词与引文查询。补查发现通过 `search_audit.py record` 写入来源与候选，首轮排名沿用原值。 |
| 指定文件夹或篇目 | 用 `inspect_folders({workspace_id, folders: [path], detail_level: "compact"})` 分页查看直接内容，范围包含子目录时再逐层遍历。用 `get_reference_info({workspace_id, cite_keys: [key], detail_level: "full", include: ["links", "locations"]})` 取得原始摘要、标识及位置。只有题名或 DOI 时用 `lookup_references_by_metadata({workspace_id, reference_metadata: [titleOrDoi]})` 反查。 |
| 取得或读远端 PDF | `get_pdf_download_links({workspace_id, cite_keys: [key]})` 给出平台已有的 PDF 地址，打开或下载后核对内容。调用 `ask_references({workspace_id, queries: [{cite_key, question}]})`，每次最多四个问题。每个问题独立说明所需的版本、方法、适用条件、数据和原文位置。核对原文页码与图表，按实际核读范围登记。 |
| 上传与验收 | 从匹配工作区的 Library 选择已核验的本地文件。需要官方入口时可用 `suggest_pdf_uploads({workspace_id, cite_keys: [key], reason})`。上传前在台账记目标键、本地文件、许可依据；向页面提交后立即记 `pending`。若页面反馈不明、识别到了其他键或进程中断，先查 Recent uploads 和原键的状态。取得原键的 PDF 可用状态并读出正文后，更新远端状态和 `upload=verified`。 |

## 用 Chrome 检索与核对全文

重庆大学图书馆与弘深搜索的具体步骤见[重庆大学馆藏指南](cqu.md)。

### 先确认选择的 Chrome 连接

用户已为该机构选定自启研究窗口时，优先调用指定服务的 `locate_library_page`。工具返回 `located` 时核对登记的 HTTPS 来源与页面内容，后续操作沿用本次连接和 `pageId`。认证跳转、目标不明确或服务不可用时停止，保留原页。不要用日常浏览器替代，不把一条连接上的编号交给另一条连接。用户未选择研究窗口时沿用下列日常模式。

1. 优先使用已经附加到日常 Chrome 的连接，或明确只附加现有会话的 `--autoConnect` 入口。核对入口用途，不能仅凭 `chrome-devtools` 这个名称判断。独立研究服务的首次调用可能启动浏览器，连 `list_pages` 也不要向它发送。入口用途不清、仅有独立服务或授权被拒时停止，不改客户端配置。
2. 在已确认的连接调用 `list_pages`，按机构域名和页面用途选择已登录的图书馆页。仅在内存中记录标签编号集合，不保存无关网址或用户信息。没有合适页面就停下说明；有多个候选且无法区分时请用户指定。不要占用其他标签或覆盖未提交的输入。
3. 使用指定的 `pageId` 调用 `take_snapshot` 核对页面。连接要求活动页时才用 `select_page`。不启动浏览器、窗口或新标签，不调用 `new_page` 或 `close_page`，不运行会打开测试页的服务自检。收到登录或验证码提示时保留原页，请用户本人操作。不要把登录提示、限流或加载中的空列表记为零命中。

### 在同一页检索和下载

1. 核对检索框、字段、查询条件和表单目标。确认在原页提交后才用 `fill` 和 `click` 或 `press_key`。对 `target="_blank"`、命名窗口或脚本弹窗，不直接点击。若页面提供可核对的普通 HTTPS 链接，确认指向预期的馆方、数据库或出版商后，在同一 `pageId` 用 `navigate_page` 访问该链接。只有弹窗流程、链接不明或可能产生新标签时停止并说明。不要拼接下载地址或跳过认证。
2. 每次跳转后复查 `pageId`、域名、题名及标签集合，刷新快照和元素 ID。页面消失、连接中断、用户重新登录或标签发生变化时，按原连接模式重新定位并核对目标，不能沿用失效的 ID 或改用其他窗口。保留用户打开的页面。按[多来源检索](search-recall.md)记录实际查询词、日期和命中信息。
3. 对照题名、作者、年份及 DOI。分别记录馆藏命中、机构授权、HTML 正文可读和本地 PDF 已核验。使用网站允许的原页下载入口。若已在原页显示 PDF，使用该文件的保存功能。站点仅允许人工下载时，标明受限并由助手查其他可用版本。超时先检查 [Chrome 实际下载目录和本地文件](versions-and-gaps.md)，排除旧文件和未完成下载。
4. 检查文件类型、页数、首页署名、中间正文及末页，与题录页码和版次交叉核对。只记录稳定来源，不导出 Cookie、授权头或带会话参数的链接。完成后在原标签返回馆藏起始页，再次核对标签集合。若用户已切换页面、仍在认证或有未提交内容，保持现场。

## 馆藏检索与回填

1. 先按[原页规则](#用-chrome-检索与核对全文)定位选定浏览器的已登录馆藏标签，逐篇复用。需要本人认证时保留页面，验证后由助手继续下载并核对文件。无可用下载时另查其他来源。
2. 从机构图书馆首页进入馆藏检索，选题名字段搜完整篇名。优先使用所属机构的统一检索入口。无匹配时再用 DOI、期刊或会议录及覆盖年份补查。也可从数据库导航进入订购的数据库。打开命中记录的全文来源，核对题名、作者、年份、DOI 和版次。文献传递入口记为可申请渠道。
3. 遇到出版商页面超时，先检查下载是否完成，然后回到同一个馆藏结果选其他来源。已有可读的 HTML 正文可按章节提取证据，缺图表单独登记。若无法在原标签内继续，保留该页并记录断点。
4. 对许可涵盖目标工作区存储与处理的具体版本，在原工作区 Library 的上传入口选择已核实的 PDF，记录提交状态为 `pending`。检查 Recent uploads 识别的引用键，用原键调用 `get_reference_info` 确认 PDF 可用，再用 `ask_references` 核对首页题名和一处正文。两者吻合后记为 `verified`，关联有误或仍在处理则保留状态待核。

## 记录与恢复

将脚本路径解释为本 skill 内的路径。台账和稿件放在研究目录，下载的论文 PDF 归入[课题文献目录](versions-and-gaps.md#本地文献目录)。以稳定的工作区 UUID 与来源标识绑定一个台账。深度检索用 `search:/完整路径`，文件夹用 `folder:/完整路径`；用户明确列出的独立文献组可用 `keys:清单名称`。相同标题的不同键先分别保留。看似同一成果的预印本和正式版需要核对版本，再决定如何计数和引用。

1. 将一页结果或完整的首轮快照 `search_results.json` 整理为 UTF-8 JSON 数组。每项含 `cite_key`、`title`、`remote_pdf`，可含 `doi`、`url`、`authors`。PDF 标记用 `true`、`false` 或 `null`（未知）。保留平台返回的全局名次 `rank`、年份 `year`（均为正整数）和相关分 `relevance`（有限数值）。缺失的可选字段可省略或填 `null`。完成首轮后用 `search_audit.py` 的 `scope` 冻结清单。后续实时刷新保留已冻结的名次、年份和相关分，实际引用版本的出版年另记在书目及矩阵。
2. 新入库论文的初始状态为 `candidate`。筛选、获得本地文件、得知许可、提交、回传验证与证据提取时分别更新对应字段。例如，已有远端全文、仅限本地阅读、已提交待识别是三种不同情况，不能由一个 PDF 标志互相推断。
3. 下次继续时读取同一台账，通过 `status` 核对总体数量，再查看 `papers` 下各键的状态与备注。导入本地旧清单时用 `sync --snapshot`，只补录台账中缺少的键，避免把刚回填的论文改回“缺全文”。实时查询结果用普通 `sync` 刷新。未出现在本页的条目和已记录的处理进度会保留。若检索范围发生变更，依据最新全集与现有筛选结果复核纳入清单。

以下命令从本次研究目录执行。`skill_dir` 为安装路径，`workspace_id` 和 `source_id` 取自上一步，`page.json` 是整理后的单页结果。示例的键替换为正在处理的真实引用键。

```bash
skill_dir="${UNDERMIND_REVIEW_SKILL:-${CODEX_HOME:-$HOME/.codex}/skills/undermind-literature-review}"
python3 "$skill_dir/scripts/ledger.py" state.json sync \
  --workspace "$workspace_id" --source "$source_id" --input page.json
python3 "$skill_dir/scripts/ledger.py" state.json status
```

已有首轮快照可直接导入。下方命令适用于允许查漏的新课题，限定清单用 `scope fixed-list`。已设置范围的项目继续使用既有范围。

```bash
python3 "$skill_dir/scripts/ledger.py" state.json sync --snapshot \
  --workspace "$workspace_id" --source "$source_id" --input search_results.json
python3 "$skill_dir/scripts/search_audit.py" state.json scope new-topic
```

## 分批筛选

按研究问题和已定的纳排标准阅读原始摘要，疑难项核读全文后再决定。每批保存为一个 JSON 数组（如 `decisions.json`）。记录判断依据，未筛条目留在候选组。以下为虚构示例。

```json
[
  {"cite_key":"Xu25","screening":"include","reason":"摘要说明在移动底盘上测量了构图误差，符合地面摄影实验条件。"},
  {"cite_key":"Li24","screening":"exclude","reason":"摘要明确平台仅为空中无人机，超出本次地面机位范围。"},
  {"cite_key":"Wu23","screening":"candidate","reason":"摘要未说明使用实车或仿真，需核对实验设置。"}
]
```

```bash
python3 "$skill_dir/scripts/ledger.py" state.json screen decisions.json
python3 "$skill_dir/scripts/ledger.py" state.json status
```

同一批次出现重复键、未知键、空理由或已有决定冲突时整批退回。原样重复提交可安全续跑。核实需要修改时，只把需修订的条目放进新一批并加 `--revise`，原决定及理由保留在 `screening_history`。单篇 `update` 与批量 `screen` 共用筛选历史。旧记录未写理由时可以直接补填。变更已有理由或有理由的决定时，明确写入新理由并用 `--revise`。例如 `python3 "$skill_dir/scripts/ledger.py" state.json update Xu25 --set screening=exclude 'reason=全文确认样本不符' --revise`。筛选结果与实际阅读进度分别登记。单篇补充已核信息可用 `python3 "$skill_dir/scripts/ledger.py" state.json update Xu25 --set evidence=abstract 'locator=原始摘要第 2 句'`。

| 可更新字段 | 记录内容 |
| --- | --- |
| `screening`, `reason` | `candidate / include / exclude`，以及基于哪些纳排条件作出判断 |
| `local_pdf`, `source_url`, `version` | 旧单版本记录的本地路径、稳定来源和所取版本。多版本用 `version-add` 登记，并由 `version-select` 指定主引版本。来源记录稳定落地页 |
| `upload_rights`, `rights_basis` | `unknown / permitted / local_only`；适用于具体版本和目标工作区用途的条款、许可页或授权依据 |
| `upload` | `none / pending / verified / blocked`；记录本次流程里的上传状态，远端原有文件单独看 `remote_pdf` |
| `evidence`, `locator`, `note` | `none / metadata / abstract / fulltext`；原文页码、表图或矩阵行和一般续查备注。逐项图表缺口用 `gap-add` 与 `gap-resolve` 记录 |

## 纳入论文的全文覆盖率

执行 `ledger.py state.json status` 后，综述与进度报告采用 `included.fulltext_coverage` 的 `numerator`、`denominator` 和 `percent`。没有纳入记录时分子、分母均为 0，百分比为 `null`，文字写“尚无纳入论文，覆盖率不适用”。有纳入记录、全部只读摘要时，覆盖率为 0%。

同篇可能有多个平台引用键。`status` 会重新核对新旧台账中的 DOI 和题名。规范化后的 DOI 和题名相同、已知作者信息一致时，`paper_identity.aliases` 列出该篇的所有原键。纳入组只使用 `screening=include` 的记录，取其中最高的已读等级，一篇计一次。版本、许可、上传及待核图表逐键保留。比如两个纳入键分别记有全文与摘要，覆盖率记为 1/1。在矩阵中列出实际引用键与别名，在 Undermind 查资料、回传或引用图表时继续用对应的原键。

同 DOI 的题名或作者有冲突时，各记录暂时分开，`paper_identity.needs_review` 列出待核键。已匹配的键纳排决定相反时也提醒核对。`included.identity_needs_review` 非空时，报告涉及的待核项。核实原文后，可用 `sync` 刷新题名或作者，用 `update` 更正所选原键的筛选决定。某键原 DOI 确实有误时，运行 `ledger.py state.json correct-doi KEY --from OLD_DOI --to NEW_DOI --reason "核实来源"`，旧值与依据保存在该键的 `doi_corrections`。

`included.total`、`evidence`、`local_pdf`、`remote_pdf` 和 `verified_uploads_available` 按纳入论文去重。`record_count`、`upload` 和 `upload_rights` 按平台原键计数，同一键的远端状态和回填验证须对应。本地状态会只读检查文件的 PDF 头和结束标记，相对路径从台账所在目录解析。能实际打开并解析页数另在下载归档时检验。用 `included.gaps` 查缺全文或缺本地文件的论文、各平台原键的远端缺口，用 `included.needs_review` 查失效路径或回填状态冲突。旧的顶层 `total`、`screening` 等仍是全部检索记录的条数。[版本台账和 Chrome 下载匹配](versions-and-gaps.md)

## 生成供排版的编号稿

将核验过的 IEEE 书目写入 `references.json`，默认 Word 导出直接使用含引用键的草稿、书目和矩阵，命令见[导出并验收 IEEE Word 稿](review-writing.md#导出并验收-ieee-word-稿)。如另需 Markdown 编号稿，可用下列命令。保留含原始键的可编辑草稿。续跑时在同一目录暂存输出，编号生成成功再替换已有 Markdown 稿，随后按[综述写作与引用](review-writing.md)生成并验收指定格式的成稿。

```bash
review_tmp=$(mktemp ./review.XXXXXX.md)
if python3 "$skill_dir/scripts/render_ieee.py" draft.md references.json > "$review_tmp"; then
  mv -- "$review_tmp" review.md
else
  rm -f -- "$review_tmp"
  exit 1
fi
```
