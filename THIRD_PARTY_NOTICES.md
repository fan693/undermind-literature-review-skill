# 第三方组件与服务

本项目的原创代码和配套文档采用 MIT 许可。以下清单记录 V2.5.0 所用的第三方组件，便于核对安装来源和复用条件。每个组件保留原作者的版权及其自身许可。

## 通过包管理器安装的依赖

技能包和插件包提供依赖清单、锁文件及启动配置。Python 和 Node.js 库由用户在本地取得，两个 ZIP 均未打包这些库的实现代码、字体或可执行程序。

| 组件及上游发行页 | 用途 | 上游声明的许可 |
| --- | --- | --- |
| [lxml 6.2.1](https://pypi.org/project/lxml/6.2.1/) | 文稿预检、解析 HTML 和 XML | BSD-3-Clause，另见发行包中的 LICENSES.txt |
| [python-docx 1.2.0](https://pypi.org/project/python-docx/1.2.0/) | Word 文档读写 | MIT |
| [typing-extensions 4.16.0](https://pypi.org/project/typing-extensions/4.16.0/) | 类型支持 | PSF-2.0 |
| [openpyxl 3.1.5](https://pypi.org/project/openpyxl/3.1.5/) | Excel 文献矩阵 | MIT |
| [et-xmlfile 2.0.0](https://pypi.org/project/et-xmlfile/2.0.0/) | 流式写入 XML | MIT，另见 LICENCE.python |
| [reportlab 5.1.0](https://pypi.org/project/reportlab/5.1.0/) | 测试用 PDF | BSD，另含字体许可 |
| [Pillow 13.0.0](https://pypi.org/project/pillow/13.0.0/) | 测试用图像 | MIT-CMU |
| [charset-normalizer 3.5.3](https://pypi.org/project/charset-normalizer/3.5.3/) | 测试环境的编码支持 | MIT |
| [marked 17.0.5](https://www.npmjs.com/package/marked/v/17.0.5) | Markdown 解析 | MIT |
| [chrome-devtools-mcp 1.16.0](https://www.npmjs.com/package/chrome-devtools-mcp/v/1.16.0) | 可选浏览器插件通过 npx 启动，独立桌面服务使用 npm ci | Apache-2.0，另见上游 THIRD_PARTY_NOTICES |

具体版本和校验值见 `requirements*.txt` 与 `package-lock.json`。插件版本固定在 `.mcp.json`。源码中的可选 Linux 桌面服务使用独立的 `tools/chrome-service/package-lock.json` 和用户安装的 Chrome、systemd。自动编辑 Codex 配置首选 Python 3.11 标准库，Python 3.10 可使用本机现有的 [tomli](https://github.com/hukkin/tomli) 或 [toml](https://github.com/uiri/toml) 模块（MIT）。复用或重新分发第三方文件时，请查看所取得发行包的完整许可和附加声明。将来若将库、字体或二进制文件直接打包，需要同时更新此清单并随包提供所需的许可与归属信息。

## 外部工具和内容

运行环境可包括 Python、Git、Node.js、npm、Poppler、LibreOffice、系统字体、Codex 和 Chrome。各工具由用户在本机安装。CI 使用 GitHub Actions 的 checkout、setup-python 和 setup-node，具体版本由工作流文件记录。

检索脚本通过 Python 标准库访问 [OpenAlex](https://help.openalex.org/api/)、[Semantic Scholar](https://api.semanticscholar.org/api-docs/graph)、[Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api/)、[arXiv](https://info.arxiv.org/help/api/tou.html)、[DataCite](https://support.datacite.org/docs/api-queries)、[Europe PMC](https://europepmc.org/RestfulWebService) 和 [OpenAIRE](https://www.openaire.eu/terms)。OpenAIRE 提供相应记录的元数据（CC BY），使用这些题录时保留归属。各服务的授权、限额和数据再利用条件分别适用。Google 学术可选用用户授权的 [SerpApi](https://serpapi.com/google-scholar-api)。另排引文可调用用户环境中的 [Pandoc](https://pandoc.org/) 和本地 CSL 样式。安装包不分发这些服务、工具或样式。分发包未包含数据库导出内容。

本项目由社区独立维护。Undermind、Google 学术、Chrome 及各数据库的名称用于说明兼容性和检索流程。商标及服务归各自权利人所有。本项目未获得这些服务的官方背书。

论文、图表、检索结果、馆藏订阅、账号和研究者自己的材料不在本项目的 MIT 授权范围内。研究者须自行取得访问与分享权限。请勿将登录凭据、论文原件或受限的数据库导出文件提交到本仓库。

## Optional Scholar mail service

The separate Linux service uses the Python standard library and the system's user systemd manager. Desktop notifications optionally use notify-send. Gmail access uses a separately installed Codex app server and a user-authorized Gmail connection. IMAPS uses a user-selected mail provider. No client binaries, credentials, mail, subscriptions or third-party service rights are distributed.
