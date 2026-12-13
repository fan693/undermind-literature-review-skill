# 版本台账和 Chrome 下载匹配

每篇论文沿用 Undermind 原始引用键。台账同时保留该篇的各个版本、综述选用的主引版本，以及需要另外核读的图表。版本名写明具体材料，如“期刊正式 PDF”“作者接受稿”“出版社 HTML 本地打印版”。版次尚未确认的文件先保留待核标记。

## 本地文献目录

PDF 默认保存在 `~/bigdata/文献/` 下。每个课题有独立子目录，名称含课题名和区分同名课题的短标识。文件名含论文题名、引用键和区分版本的内容指纹。已有综述和台账沿用原项目目录。新项目的研究计划、综述、证据矩阵和台账保存在课题目录内的 Research 下，交付稿与该目录并列。

在研究目录运行下列命令，第一条查询本课题的 PDF 目录，第二条把已经核对过的下载文件复制进去并登记实际路径。用真实引用键、文件路径和版名替换示例。通过 Undermind、开放来源和馆藏取得的 PDF 均可这样登记。Chrome 文件也可用下节的匹配命令归档，原下载文件继续保留。

```bash
skill_scripts="${UNDERMIND_REVIEW_SKILL:-${CODEX_HOME:-$HOME/.codex}/skills/undermind-literature-review}/scripts"
python3 "$skill_scripts/ledger.py" state.json pdf-dir
python3 "$skill_scripts/ledger.py" state.json version-add Li24 \
  --file "$downloaded_pdf" --label '作者接受稿'
```

续跑时同时核对课题归档目录、台账已登记的位置和旧项目的 `pdfs/`。发现同一文件可直接复用。若归档目录里已有 PDF，台账尚未登记，以该目录为 `--downloads` 运行匹配并核对归属。同一论文各版的可打开路径见 `versions` 输出。交付时附本课题目录的绝对路径链接。用户另指定文献根目录时，可用环境变量 `UNDERMIND_PDF_ROOT` 设置该位置。

## 续补从本地开始

先看已归档文件和待核项，再在 Chrome 实际下载目录匹配已完成的 PDF。同一内容改名、第二次运行或经过不同下载路径时，复用已有版本。用户文件留在原处。数字文件名照常读取首页。对候选不唯一、标识相互矛盾、首页无法提取的条目，先核读首页、作者、卷页与该文书目，再决定关联。匹配不需要连接 Chrome 调试端口或重新请求会话授权。

下面以 Linux 为例。在综述目录执行，脚本变量也可替换为本技能安装位置。

```bash
skill_scripts="${UNDERMIND_REVIEW_SKILL:-${CODEX_HOME:-$HOME/.codex}/skills/undermind-literature-review}/scripts"
python3 "$skill_scripts/ledger.py" state.json status
python3 "$skill_scripts/match_downloads.py" state.json
```

若已知具体目录或文件，可分别传 `--downloads DIR` 或 `--file FILE`。旧项目有 `pdfs/` 时可用 `--downloads pdfs` 核对此前保存的文件。Chrome 有多套配置时按最后使用的配置定位，也可传 `--profile PROFILE` 指定含 `Preferences` 的目录。先看匹配结果，再用相同输入加 `--apply`，将身份明确的文件归入课题文献目录并登记。自动匹配存疑时，输出候选；核对原文后，可用 `--file FILE --key KEY --apply` 指定归属。归档结果会附该论文当前的引用版本与待核图表。确认是同篇不同版时分别登记。只有未找到合适本地版本，或已有文件确实缺少本次所需图表，才继续寻找能补该项的来源。遇到同一出版社连续超时，把相应原键及所缺材料一并记下，转向其他可用来源，连接恢复或有新版本线索时再试。

## 登记各版并选用综述引用的版本

```bash
python3 "$skill_scripts/ledger.py" state.json versions Li24
```

登记返回稳定的版本 ID。核实版次、来源或定位后，可按该 ID 用 `version-edit` 补记。可在线核读的 HTML 版本使用 `--format html --source-url URL` 登记。阅读依据为出版社 HTML 的本地打印版时，用 `--format pdf` 登记本地文件，并在版本名中写明“HTML 打印版”。已核读、决定用作主引的版本通过 `version-select` 显式选择。下面以从 Chrome 另行归档、已核实为期刊正式版的文件为例，`PUBLISHED_ID` 替换为这份文件的 ID。

```bash
python3 "$skill_scripts/ledger.py" state.json version-edit Li24 PUBLISHED_ID --label '期刊正式 PDF'
python3 "$skill_scripts/ledger.py" state.json version-select Li24 PUBLISHED_ID --locator '印页 12–14，方法与结果' --evidence fulltext
```

`--evidence` 记录该版本的阅读等级，按实际情况填 `none`、`metadata`、`abstract` 或 `fulltext`。省略时恢复该版本已有的记录，未核读的新版本默认为 `none`。选定后也可以用 `update Li24 --set evidence=abstract` 补录。论文级全文覆盖率保留旧版本已核读的事实，正文和实验数据按实际引用版本核对。新增版本本身只证明文件已取得。先打开相应页面核实证据，再决定是否更新阅读状态和综述引文。旧台账中已经记录的单版可继续查看和使用。旧备注中若写有具体缺图、缺表，续补时把可辨认的图表逐项登记，保留原备注。

## 只关闭实际核到的图表缺口

为每项缺口选同篇内稳定的 ID，例如 `table-2`、`figure-3b`。发现某一版缺该项时，在 `gap-add` 加 `--missing-in VERSION_ID`，可分次追加已核实缺失的版本。下次先查新到或尚未检查的版本。在说明中写出缺整张图、子图、图例、坐标轴，还是具体表格单元。文中提到“见表 2”且网页仅显示表题时，表中数值仍待核。打印版和正式版页数不同的，分别使用实际阅读版本的原文定位。

```bash
python3 "$skill_scripts/ledger.py" state.json gap-add Li24 table-2 \
  --kind table --label '表 2' --detail '缺基线行的均值和单位，网页只显示表题'
python3 "$skill_scripts/ledger.py" state.json gap-resolve Li24 table-2 \
  --version PUBLISHED_ID --locator '印页 14，表 2，第 3 行，均值及单位'
```

从新版中确认了表 2，就把这项补证绑定到新版和该处位置。其他待核项继续保留；如果综述主要依据的仍是原接受稿，只更新矩阵中表 2 对应的发现。若结果或数字发生变化，再同步受影响的正文、Word 表格和参考文献。第三方回传许可另按该具体版本核对。

按纳入论文汇总可读清单时，运行下列只读命令。输出可用于全文获取记录；清单逐篇显示主引版本，并按项列出待核图表或已核图表的补证版本与位置。

```bash
python3 "$skill_scripts/version_report.py" state.json
```
