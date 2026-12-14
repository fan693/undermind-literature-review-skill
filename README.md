# 多来源文献综述

`undermind-literature-review` 把 Undermind、Google 学术和学科数据库的检索结果放进同一份台账。按同一标准筛选、核读和记录页码或图表位置，再生成带 IEEE 引文的可编辑中文 Word 稿。

**V2.7.1 自动检索与学术综述** · [MIT 许可证](LICENSE) · [第三方声明](THIRD_PARTY_NOTICES.md) · [参与开发](CONTRIBUTING.md) · [安全与隐私](SECURITY.md)

Copyright (c) 2026 fan693。项目独立维护，与 Undermind、Google 或其他检索服务没有官方隶属关系。MIT 许可涵盖本项目的原创代码、工作流、提示词、模板、文档和测试。外部服务访问权、论文、数据库内容与用户自己的研究资料由各自的权利人管理。

## 重庆大学同学从这里开始

已有登录页面时，可以直接告诉助手“复用重庆大学图书馆的弘深搜索，按题名或 DOI 查这篇论文，核实全文权限”。[重庆大学馆藏指南](references/cqu.md)介绍原页复用、本人登录、全文核对和常见问题。本项目由个人独立维护，安装包不提供学校账户或订阅权限。

在 Linux 图形桌面上，也可以选择独立研究 Chrome。从仓库根目录执行 `python3 tools/chrome-service/manage.py install --preset cqu`，再按[客户端接入说明](https://github.com/fan693/undermind-literature-review-skill/blob/main/tools/chrome-service/README.md#接入客户端)配置。首次在研究窗口自行登录。后续使用原标签，不重复启动。普通技能、插件和其他学校的自定义入口均可单独使用。

从干净源码运行 `python3 -BS tools/build_cqu_bundle.py dist/cqu` 可生成供同学安装的独立 ZIP 和 SHA-256 校验文件。解压后从包内 README.md 开始。该包已带可选的研究浏览器程序，无需访问源码仓库。

## 持续跟踪新论文（可选）

项目提供独立的 Google 学术快讯监听服务。绑定已有 Gmail 连接或 IMAPS 邮箱，为每个订阅指定检索式和增量台账，按设定的小时数自动查收、核验、去重并记录待筛论文。普通技能包和插件包均不会连接邮箱或安装定时器。详见[快讯服务安装与回退指南](https://github.com/fan693/undermind-literature-review-skill/blob/main/tools/scholar-service/README.md)。

## 第一次使用

V2.7.1 支持 Linux 和 WSL。台账、状态、索引和安装包管理使用 Python 3.10 及以上版本的标准库。七个默认题录接口使用 Python 标准库，Undermind 使用宿主连接，馆藏访问需本人已有权限。整理本地资料无需连接浏览器。

从可信的源码根目录或已校验、解压的技能包根目录运行。脚本位置记录为绝对路径，之后可以切换到课题目录。

```bash
export UNDERMIND_REVIEW_SKILL="$(pwd -P)"
cli="$UNDERMIND_REVIEW_SKILL/scripts/review.py"
python3 -B "$cli" --version
python3 -B "$cli" doctor
```

查看 `literature_root` 和 `writable`。默认文献库是 `~/bigdata/文献`，可先设置 `UNDERMIND_PDF_ROOT` 改用自己的目录。首次检查仅读取最近一级已存在目录的权限，`init` 才会创建新课题。在外接设备上使用时先检查挂载状态。

**继续已有课题**时，指定原来存放 `state.json` 或 `review.json` 的目录。

```bash
python3 -B "$cli" status "/原课题/Research"
```

台账版本 1、计划版本 2 和原有引用键、课题 ID、论文路径都可沿用。仅有台账时可继续用原来的 `ledger.py`、索引和旧稿导出命令。读取状态无需迁移。[接续说明](references/v2.1.md)

**新建课题**时，在技能目录以外选择文献库，然后执行下列命令。

```bash
python3 -B "$cli" init --question '多人交叉换位时，单机如何重现参考镜头的主体选择？'
```

默认按[独立学术综述](references/formal-review.md)完成中英文题名与摘要、问题界定、选文方法、主题比较、研究评述、局限与结论。新课题按实际引用去重，默认至少 40 篇，固定清单按原范围。用户指定篇数可用 `--min-references N`。写开题或论文章节选 `--purpose chapter`，研发报告选 `--purpose rd`。既有课题按原计划继续。操作手册和练习另册提供。

在可以读取本目录 [SKILL.md](SKILL.md) 的助手中提出研究目标。例如

> 帮我调研地面机器人怎样在多人移动时保持构图。联合检索 Undermind、Google 学术和 IEEE Xplore，先列出每个来源独有和重合的候选论文，再给出建议精读清单。

[完整流程](references/workflow.md) · [检索与去重](references/search-recall.md) · [跨课题文献库](references/catalogue.md) · [PDF 归档](references/versions-and-gaps.md)

## 准备文档导出环境

需要校验稿件、生成 Word 和 Excel 时，安装 Node.js 22.12 以上的 22.x、npm、Python venv 和 Poppler。可选的成稿 PDF 还需 LibreOffice Writer 与合适的中文字体。Ubuntu 可用 `sudo apt install python3-venv poppler-utils libreoffice-writer fonts-noto-cjk` 安装文档工具。

在保存了上面 `cli` 变量的同一终端准备环境。首次下载依赖需要网络，预检和导出在本地执行。

```bash
python3 -m venv "$HOME/.venvs/undermind-review"
. "$HOME/.venvs/undermind-review/bin/activate"
python -m pip install --require-hashes -r "$UNDERMIND_REVIEW_SKILL/requirements.txt"
python -BS "$cli" dist runtime --apply
python -B "$cli" doctor --require publish
```

以后再用时激活这个虚拟环境即可。`dist runtime` 把锁定的 marked 放在用户目录下，技能包和插件缓存可以共用。遇到依赖缺失、网络或更新问题，参阅[安装排查、升级与回退](references/v2.2.md)。

默认 `publish` 生成供本人续做的完整本地归档，含工作区标识、台账和已登记的原文。对外提供成稿用 `publish --share`，按需加 `--pdf`。分享稿省去隐藏引文键并检查常见敏感链接参数，发出前仍需复核。两种模式都只在本地生成文件。[交付说明](references/publishing.md)

## 自动执行检索计划

新建标准综述会生成可填写的 `draft.md`。助手按[检索与续查流程](references/automation.md)拆分问题并执行 `python3 "$cli" discover "$project" --apply`。无平台绑定的新本地课题可加 `--local`。筛后加 `--verify-dois` 核对 DOI 并追引。只在登录或验证必须本人操作时保留现场并提示，来源不可用时自动补查其他来源。读者无需手动查库或导出题录。已有计划与固定清单沿用原范围。

定稿另提供 RIS、BibTeX 与审读记录。按需附上适合读者、课程或指定工具的导读、手册和练习。[另排 APA、GB/T 7714 或 Word 样式](references/publishing.md)。从旧版更新请从已核验的 V2.7 源码或新安装包运行新版安装器。

## 直接检索论文

```bash
python3 -BS "$cli" search - fetch --query "robot cinematography" --limit 5
python3 -BS "$cli" search - scholar --query '"robot cinematography"'
```

第一条独立查询将关键词发给 OpenAlex、Semantic Scholar、Crossref、arXiv、OpenAIRE、DataCite 和 Europe PMC。可用 `--providers` 限定来源。第二条生成 Google 学术链接，兼容已有 RefMan。已授权的邮件提醒可用 `discover --scholar-alerts` 作为增量来源。Google 学术自动查询只在明确启用相应接口时运行。两条都不写课题。检索式、按 DOI 核对、双向引文、分页重试与合账见[多库检索指南](references/online-search.md)。从 V2.2 升级时请从可信的新包使用新版安装器，详见[升级步骤](references/v2.2.md)。

## 复用日常 Chrome 检索馆藏

默认在日常 Chrome 已登录图书馆的标签页中执行检索、核对来源并保存 PDF。已明确配置自启研究窗口的用户可沿用下节的图书馆定位工具。技能默认只复用现有页面，不新开浏览器、窗口或标签页。需要授权时由本人确认。没有合适页面时会停下说明。[原页检索与下载](references/operations.md#用-chrome-检索与核对全文)

## 可选的 Chrome 桌面自启服务

独立研究窗口有自己的登录状态。仅复用日常 Chrome 时可跳过本节。希望 Codex、Claude Code、pi 的 MCP 扩展和 VS Code 共用独立的研究窗口时，按[安装与多客户端接入指南](https://github.com/fan693/undermind-literature-review-skill/blob/main/tools/chrome-service/README.md)操作。服务在 Linux 图形桌面登录后自动启动。默认首次调用时打开专用 Chrome。也可用 `configure-library` 指定图书馆主页，登录桌面后自动打开研究窗口。后续用 `locate_library_page` 定位原页，学校账号需要在该窗口单独登录。

在源码根目录执行以下命令即可单独安装服务并检查状态。需要 Google Chrome、Node.js 22.12 以上、npm 和 systemd 用户会话。最后一条命令只输出连接片段，可将 `generic` 换为 `codex`、`claude`、`pi` 或 `vscode`。

```bash
python3 tools/chrome-service/manage.py install
python3 tools/chrome-service/manage.py status
python3 tools/chrome-service/manage.py client-config --client generic
```

普通技能包和插件包都不安装此服务。转发使用私有 Unix 套接字和浏览器管道。仅接入信任的本机客户端，注意所有客户端共用研究标签页。需要保留日常浏览器连接时可以继续使用下面的插件。

## 可选的 Chrome 插件

已有仅附加日常浏览器的 `chrome-devtools` 连接时可直接使用 [SKILL.md](SKILL.md)。需要插件提供连接时，在桌面 Chrome 所在设备准备支持 `codex plugin` 的 Codex CLI、Node.js 和 npm。插件通过 npx 加载 [Chrome DevTools MCP 1.16.0](https://github.com/ChromeDevTools/chrome-devtools-mcp/releases/tag/chrome-devtools-mcp-v1.16.0)。使用前请确认网络和服务访问权限。

**仅注册干净的插件包目录。** Codex 会把注册源复制到本机缓存，可能包含 Git 忽略的文件。请将开发目录、课题、凭据和虚拟环境留在注册目录外。源码目录没有可直接注册的市场入口。

从[干净的 Git 提交构建](references/v2.2.md#从干净的独立-git-仓库构建)或取得可信的两份 ZIP 和校验表。将 `release` 换成这三份文件所在的绝对路径。下面用专用的新目录解压插件，无需预先安装技能。校验失败时停止，核实来源后重试。

```bash
release="/实际发布包目录"
market="$HOME/.local/share/undermind-literature-review/plugin-2.7.1"
plugin="$market/undermind-literature-review"
(cd "$release" && sha256sum -c SHA256SUMS) &&
  mkdir -p "$(dirname "$market")" &&
  mkdir "$market" &&
  python3 -m zipfile -e "$release/undermind-literature-review-2.7.1-plugin.zip" "$market" &&
  python3 -BS "$plugin/scripts/review.py" dist verify "$plugin" --marketplace &&
  codex plugin marketplace add "$plugin" &&
  codex plugin add undermind-literature-review@literature-review
```

保留市场目录供宿主使用。市场名为 `literature-review`，已有旧版用户先看[升级说明](references/v2.2.md)。需要从插件导出文档时，在上方文档准备步骤中以 `plugin` 为技能根，确保运行脚本的终端使用已准备的 Python 环境。

打开 Chrome 144 或更新版，在 `chrome://inspect/#remote-debugging` 启用调试，核对并确认连接请求。调试连接可以读取和操作多个标签，建议使用专门的研究资料目录，只打开相关页面。登录、验证码及订阅授权由本人处理。[Chrome 连接说明](https://developer.chrome.com/blog/chrome-devtools-mcp-debug-your-browser-session) · [操作与断线处理](references/operations.md#用-chrome-检索与核对全文)

## 开发与回归

完整测试使用 Python 3.12、上述文档工具和 Git。测试使用合成题录和临时文件。以下命令从源码根目录运行。

```bash
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --require-hashes -r requirements-dev.txt
python -m pip check
python -BS scripts/review.py dist runtime --apply
python -B scripts/review.py doctor --require tests
python -B -m unittest discover -s scripts/tests -v
python -B -m unittest discover -s tools/tests -v
```

CI 另外在 Python 3.10 运行台账、安装、索引和 Word 兼容测试。该环境只安装 `requirements.txt`。完整测试使用的 Pillow 13 需要 Python 3.11 及以上版本。[上游说明](https://pillow.readthedocs.io/en/stable/releasenotes/13.0.0.html)

维护者可在构建后运行以下可选检查。它会在临时 HOME 和 CODEX_HOME 内使用本机 Codex CLI，确认源码样例不能直接注册，并逐文件比对插件缓存和原包。此检查不连接浏览器。

```bash
python3 -BS tools/check_plugin_install.py dist/undermind-literature-review-2.7.1-plugin.zip
```


### 单独构建桌面服务

在干净的源码提交上运行以下命令，指定新的输出目录。构建仅从 Git 提交读取服务文件及许可文档。ZIP 文件名包含提交短标识，旁边的校验文件可用于核对传输。请从可信来源核对校验值，避免分享运行过的安装目录。

```bash
python3 -BS tools/build_chrome_service.py dist/chrome
(cd dist/chrome && sha256sum -c *.sha256)
```
