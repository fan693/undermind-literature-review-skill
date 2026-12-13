# V2.3 多库检索

只查题录时无需登录 Undermind。使用当前技能的 `scripts/review.py`。以下命令用 `-` 表示独立查询，全程不创建课题、不写台账。命令只把检索词或 DOI 发给选定的数据库。联网前请把未公开的课题资料改写成可公开的检索词。不要把文件路径、账号或私人链接用作搜索词。

```bash
cli="$UNDERMIND_REVIEW_SKILL/scripts/review.py"
python3 -BS "$cli" search - fetch --query "robot cinematography" --limit 5
python3 -BS "$cli" search - fetch --doi "10.1038/nature14539"
python3 -BS "$cli" search - scholar --query '"robot cinematography" "ground robot"'
```

## 按问题选择来源

`fetch --query` 默认按顺序各查四个库的一页。用 `--providers` 指定一个或多个来源，`--limit` 为各库每页 1 到 50 条，默认 10 条。`--page` 从 1 开始。翻页时保持来源、检索式、排序、每页数量和批次名一致。检查各库实际题录再决定是否翻页。不同库的排名和被引数分别保留，不能将各自的第 1 名视为同等相关。

| 选择 | 检索行为 |
| --- | --- |
| `openalex` | [OpenAlex](https://help.openalex.org/api/) 的作品搜索，适合跨学科初查。出现额度限制时可在本机设置可选的 `OPENALEX_API_KEY`。 |
| `semantic-scholar` | [Semantic Scholar](https://api.semanticscholar.org/api-docs/graph) 按相关性检索，也能向前、向后追引。可配置 `S2_API_KEY`。显式传 `--s2-order citations` 时从按被引数降序的关键词结果中取指定页，限首批最多 1000 条。两种排序单独记录，服务不会自行切换。 |
| `crossref` | [Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api/) 用题名和题录线索匹配。已知 DOI 可单独用 `fetch --doi` 查询，返回 DOI 不符时停止该页。入选前仍需核对题名、作者和版本。 |
| `arxiv` | [arXiv](https://info.arxiv.org/help/api/user-manual.html) 按提交时间倒序。普通词按 AND 组合，引号保留词组。以 `ti:`、`abs:`、`cat:`、`all:` 等开头可直接提供原生检索式。保留带版本的预印本页面，人工核对正式版本。 |

两种 API 密钥均为可选项，只从对应的环境变量读取。不要在命令行、源码、聊天或课题文件中粘贴密钥。请求仅发往内置 HTTPS 接口，不跟随跳转，不使用浏览器 Cookie。限速文件存放在用户的缓存目录，按来源记录下次最早请求时间，不保存查询、题录或密钥。同一账户的本机请求按来源串行。[arXiv 的使用要求](https://info.arxiv.org/help/api/tou.html)也适用于多机合计请求，请避免多机同时查询。

## 继续已有课题

先确认课题、检索范围和 Undermind 首轮快照。仅对新课题或已授权扩检的台账设置 `scope new-topic`。在固定清单中只核对清单内的题录，不能用独立入口绕过范围限制。下面示例从课题目录运行。

```bash
python3 -BS "$cli" search state.json status
# 完整导入首轮，确认本课题允许扩检之后再执行
python3 -BS "$cli" search state.json scope new-topic
python3 -BS "$cli" search state.json fetch --query "robot cinematography" --providers openalex crossref --limit 5 --apply
python3 -BS "$cli" search state.json fetch --query '"robot cinematography"' --providers semantic-scholar --s2-order citations --apply
python3 -BS "$cli" search state.json fetch --query 'ti:"robot cinematography"' --providers arxiv --apply
python3 -BS "$cli" search state.json fetch --references 原引用键 --apply
python3 -BS "$cli" search state.json fetch --citations 原引用键 --apply
python3 -BS "$cli" search state.json status
```

- 有台账时省略 `--apply` 仍会联网，在内存中演示合并。再次用 `--apply` 会重新查询尚未登记的页面。希望先冻结原始结果时，先用 `-` 查询，将返回数组 `results` 中各项的 `event` 对象独立存为 JSON。确认后按[检索记录](search-recall.md#记录与续跑)逐个 `record`，无需再次联网。
- 使用 `--apply` 时每个来源独立提交，写入前重新核对课题与检索范围。相同批次的同一请求会复用已有事件，返回 `reused: true`。查询结果按 DOI 和题录核对，身份冲突保留为 `needs_review`。引文追溯须提供已在台账登记且有 DOI 的真实键，发送给数据库的标识只有 DOI。
- 一个来源受限时其余来源继续。退出码 2 配合 JSON 的 `incomplete` 表示部分或全部来源不可用，已取得的结果仍可用。仅 `completed` 且本页确实为空才表示该页没有命中。未完成、HTTP 404 和 429 都不能用作零命中证据。命令参数错误也会返回非零状态并给出用法。
- 先查看各来源的 `note`。待服务恢复后，仅对受限来源换用新批次，如 `--providers openalex --run-id retry-2`。旧受限事件保留，汇总中可能仍为 `partial`，复查最新事件。默认批次为 `initial`。同一批次不要中途改动页大小。
- 题录只说明候选来源。不能由接口返回、被引数或摘要推断已经读过全文。原有台账、全文版本及筛选决定保留。

## 可选 Google 学术接入

按[自动检索流程](automation.md)执行。已明确启用第三方 [SerpApi Google Scholar 接口](https://serpapi.com/google-scholar-api)的环境可在宿主安全设置中提供 `UNDERMIND_SCHOLAR_SERPAPI_KEY`。配置该专用变量表示允许 `discover` 将检索式和分页发给此服务并消耗接口额度。每页最多 20 条，默认不启用。单独调用使用 `search - fetch --providers scholar-api --query "…"`。记录真实渠道，不把片段当原文或摘要。禁止在命令行、台账、日志或仓库保存密钥。

无接口时由助手继续其他数据库、引文网络和可核实的学术来源，标明 Google 学术未覆盖，不要求读者自行导出。保留 `scholar` 作为已有 RefMan 文件的兼容入口。仅生成链接的状态为 pending，不自动抓取结果页，也不占用馆藏标签。

```bash
python3 -BS "$cli" search state.json scholar --query '"robot cinematography"' --page 1
python3 -BS "$cli" search state.json scholar --query '"robot cinematography"' --page 1 --ris result.ris --rank 3 --apply
```

实际检索日期默认为今天，补录旧结果传 `--date YYYY-MM-DD`。一次最多读入同一页的 20 条已核对记录。仅导入单篇时可填已核对的实际 `--rank`，没有排名时留空。缺少 DOI 和稳定落地页时，用 `--doi` 或 `--url` 补齐单篇，避免把临时下载链接或带参数的会话地址写入台账。BibTeX 或其他格式按[手工题录流程](search-recall.md)处理。

有确切记录证明该页零命中时，可将导入参数替换为 `--no-hits`。登录、验证码、限流或没有查看结果时，用 `--unavailable "原因及继续位置"`。只记录有证据的查看范围。精确的引文追溯另按原流程登记种子和来源。
