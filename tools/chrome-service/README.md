# 可选的 Chrome 桌面服务

在 Linux 桌面上，让 Codex、Claude Code、pi 的 MCP 扩展和 VS Code 共用一个研究浏览器。服务在用户登录图形桌面时启动，默认在第一次调用浏览器工具时打开 Chrome。也可以指定图书馆主页，让研究窗口在登录桌面后直接就绪。关闭浏览器后，下一次调用会重新打开它。启动服务不需要先运行 Codex。

只使用本地台账、文稿导出或已有浏览器连接时，可以跳过本目录。安装技能包或插件包不会自动安装本服务。

## 选择浏览器

| 想要的效果 | 入口 |
| --- | --- |
| 多款本机客户端共用研究标签页，减少重复的连接授权 | 安装本服务，各客户端运行同一个 `connect` |
| 直接操作日常 Chrome 已有的标签页 | 沿用插件的 `--autoConnect`，按 Chrome 提示确认 |

本服务通过 [Chrome DevTools MCP](https://github.com/ChromeDevTools/chrome-devtools-mcp) 启动[独立的持久化资料目录](https://developer.chrome.com/blog/remote-debugging-port)。首次使用时，在研究窗口自行登录需要的网站。不会复制日常 Chrome 的 Cookie、密码或历史记录。登录过期、验证码及订阅授权仍由本人处理。日常浏览器仍按 [Chrome 原有规则](https://developer.chrome.com/blog/chrome-devtools-mcp-debug-your-browser-session)请求连接许可。

**只给可信任的客户端接入。** 服务通过私有 Unix 套接字和浏览器管道通信，不开放 TCP 调试端口。同一系统用户下的程序可能访问服务，所有已接入客户端都能操作研究窗口里的标签页。每次操作前先核对页面编号，不要在该窗口处理无关的私人信息。服务启用部分敏感网络头脱敏，页面、正文和工具返回内容仍可能包含隐私数据。各客户端自己的授权设置继续生效。

## 安装一次

需要普通用户的 Linux 图形桌面、运行中的 systemd 用户会话、`/run/user/<UID>`、Google Chrome、Node.js 22.12 或更新版本、npm 和 Python 3.10 以上。自动修改 Codex 配置推荐 Python 3.11 以上。Python 3.10 需要本机已有 tomli 或 toml 才能使用 `--codex`。手动配置和其他客户端不需要这些模块。

在源码的 `tools/chrome-service/` 或独立 ZIP 解压后的 `undermind-review-chrome/` 目录里打开终端，先检查环境。

```bash
systemctl --user is-active graphical-session.target
google-chrome --version
node --version
npm --version
python3 --version
```

确认第一行返回 `active`。以下两种安装方式选一种。首次需要联网获取锁定的 chrome-devtools-mcp 1.16.0，安装过程用 `npm ci --ignore-scripts`，运行时不通过 npx 下载。无需 sudo。

```bash
# 只安装服务，所有客户端都由自己选择
python3 manage.py install
```

```bash
# 或者同时为已配置的 Codex 切换用户级 chrome-devtools 入口
python3 manage.py install --codex
```

默认目录为 `~/.local/share/undermind-review-chrome`。自选目录时给安装命令加上 `--root "/绝对路径"`，使用 Git 仓库外独立、当前用户私有的空目录。此后将下文的 `service` 换成实际目录。从安装目录运行其中的管理脚本，无需保留源码。

```bash
service="$HOME/.local/share/undermind-review-chrome"
python3 "$service/manage.py" status
```

正常输出包括 `enabled`、`active` 和 `Ready`。自启的时间点是**登录图形桌面后**，服务不会更改系统的自动登录设置。浏览器文件工具的工作范围为安装目录内的 `workspace/`。需要导入文件时，请先将允许使用的副本放到那里。

## 重庆大学图书馆预设

首次安装时可直接用下列命令代替普通 install。选择自动配置 Codex 时在安装命令末尾追加 `--codex`。桌面登录时服务尝试在唯一空白页载入[重庆大学图书馆](https://lib.cqu.edu.cn/index)。首次登录与验证码由使用者本人完成，浏览器资料保存在本机的独立目录。

```bash
python3 manage.py install --preset cqu
service="$HOME/.local/share/undermind-review-chrome"
python3 "$service/manage.py" locate-library --preset cqu
```

已安装本版的用户可显式切换到重庆大学，先保存研究窗口中的工作。重启会关闭该研究窗口。

```bash
python3 "$service/manage.py" configure-library --preset cqu
systemctl --user restart undermind-review-chrome.service
python3 "$service/manage.py" locate-library --preset cqu
```

旧版管理脚本可直接使用 `configure-library --url https://lib.cqu.edu.cn/index`，重启后使用 `locate-library`。新旧设置兼容。定位时核对 `located`、来源 `https://lib.cqu.edu.cn` 和当前页面编号。再核对弘深搜索或统一检索入口以及本人的实际权限。不要用带会话参数的登录链接作为主页。停用步骤见下一节。

## 可选的图书馆自启

需要登录桌面后自动打开研究 Chrome 时，把下面的示例换成图书馆的公开 HTTPS 主页。不要使用登录回调、带参数的检索结果或包含账号信息的链接。设置只保存在安装目录下的私有 `library.json`。保存研究窗口中的工作后重启服务，重启会关闭该窗口。

```bash
python3 "$service/manage.py" configure-library --url https://library.example.edu/index
systemctl --user restart undermind-review-chrome.service
python3 "$service/manage.py" status
python3 "$service/manage.py" locate-library
```

桌面登录后服务主动启动研究 Chrome。只有唯一标签是空白页时，服务才会在原页访问主页。已打开图书馆时按 HTTPS 来源匹配，优先使用已选中的馆藏页。只有登录跳转、其他网站或多个无法区分的页面时保留现场。不会打开额外标签，也不会请求接管日常 Chrome。首次在研究窗口完成学校登录，认证过期时再由本人处理。

在已接入的客户端调用无参数工具 `locate_library_page`。取得 `located`、预期的 `origin` 和 `pageId` 后，在同一连接的该页确认馆藏身份并检索。重新登录、断开重连或服务重启后再次定位，不能把标签编号长期保存。定位成功只代表网址匹配。明确的 401、403 或 429 标准错误页会返回 `access_denied`，请保留原页并检查网络、授权或限流提示。网络暂时不可用时，先检查研究窗口的实际页面，联网后再定位。找不到工具时先确认使用的是当前安装的 `connect`，再重连客户端。

要恢复默认按需启动，保存工作后执行下面的命令。保留研究资料和客户端配置。

```bash
python3 "$service/manage.py" configure-library --clear
systemctl --user restart undermind-review-chrome.service
```

## 接入客户端

所有客户端共用同一条本机 stdio 命令 `$service/connect`，不传参数。配置文件里使用生成的绝对路径。下列 `client-config` 命令只在终端输出配置片段，不读取账户设置或替你写入客户端。生成内容含本机路径，留在本机。不要把整个客户端配置、安装目录或登录资料放进仓库。

### Codex

已选择 `install --codex` 时不必再添加。该选项使用已有的 `config.toml`。没有同名入口时添加一节，已有简单命令时仅替换启动行并记录原值。遇到自定义参数、禁用的服务或其他冲突会停止。需要手动配置时运行以下命令，将输出合并到[用户配置](https://developers.openai.com/codex/mcp/)，避免出现重复表。

```bash
python3 "$service/manage.py" client-config --client codex
```

重启客户端，使用 `codex mcp get chrome-devtools` 检查命令。避免同时启用插件的自动连接入口，否则仍可能询问是否连接日常浏览器。

### Claude Code

在终端检查 `claude mcp list`。没有同名服务时，用 [Claude Code 的用户范围](https://code.claude.com/docs/en/mcp)添加单个 JSON 条目。已有同名服务时先保存原设置，再选择是否替换。

```bash
entry="$(python3 "$service/manage.py" client-config --client claude)" &&
  claude mcp add-json --scope user chrome-devtools "$entry"
claude mcp get chrome-devtools
```

重开会话后可用 `/mcp` 确认。撤销本次新增的入口可用 `claude mcp remove chrome-devtools --scope user`。

### pi 的 MCP 扩展

pi 的接入方式取决于已安装的扩展。以下示例适用于按 `servers.chrome` 读取本地 stdio 服务的桥接扩展。请先核对你的扩展采用的配置格式。

```bash
python3 "$service/manage.py" client-config --client pi
```

保留原有服务名、其他服务及超时设置，仅合并生成的 `command` 和空的 `args`。原来传给浏览器的 `--autoConnect`、`--workspace` 等参数不能再传给 `connect`。使用 `mcpServers` 的扩展可改用 `--client generic`。通过扩展自己的重连命令或新会话重新加载，确认同一浏览器只由一个扩展管理。撤销时恢复该条目的旧命令和参数。

### VS Code

```bash
python3 "$service/manage.py" client-config --client vscode
```

在命令面板执行 `MCP: Open User Configuration`，将输出中的 `servers.chrome-devtools` 合并到[用户级 mcp.json](https://code.visualstudio.com/docs/agents/reference/mcp-configuration) 的 `servers` 对象，保留已有的其他服务及 `inputs`。通过 `MCP: List Servers` 选择本机配置中的 `chrome-devtools` 并启动。需要时重新加载窗口。使用远端或云端会话时，先核对命令实际执行的主机。撤销时只移除新增条目。

### 通用 stdio 客户端

```bash
python3 "$service/manage.py" client-config --client generic
```

适用于接受 `mcpServers` 的本地客户端。只支持 HTTP 的客户端无法直接使用本机启动命令。

## 验证、暂停和卸载

启用图书馆自启后，在两个客户端里调用 `locate_library_page` 核对同一页面。默认模式可通过 `list_pages` 核对已有标签。仅能列出工具说明 MCP 传输已就绪，调用浏览器工具后才能验证 Chrome。服务离线时会停止连接，不会改用日常浏览器。

- 找不到服务时，检查 `systemctl --user status undermind-review-chrome.service` 以及当前是否已登录图形桌面。
- 只看到其他浏览器的标签时，核对客户端指向的 `connect` 路径，并检查是否同时启用了 `--autoConnect`。
- 停止或卸载会关闭研究浏览器。先保存工作，再选择下面的操作。暂停后各客户端仍指向服务。

```bash
# 暂停并取消登录自启
systemctl --user disable --now undermind-review-chrome.service
# 恢复并重新启用登录自启
systemctl --user enable --now undermind-review-chrome.service
```

卸载用 `python3 "$service/manage.py" uninstall`。保留 `profile/`、`workspace/` 和已配置的 `library.json`，原目录重装会继续使用这些设置。安装时使用过 `--codex` 的，卸载器会尝试恢复由它改动的命令，发现冲突时停止。手动配置的客户端要分别撤销。更新时可卸载后在相同目录安装新包，重新选择是否切换 Codex。

## 维护者复验

从完整源码根目录运行 `python3 -B -m unittest discover -s tools/tests -v`。在有现用服务的机器上可用独立实例复验。以下命令使用不同的用户单元、浏览器资料目录和套接字，不改正式客户端配置。每次选用尚未占用的实例名。

```bash
trial="$(mktemp -d)"
python3 tools/chrome-service/manage.py install --root "$trial" --instance smoke
python3 "$trial/manage.py" status
python3 -BS tools/check_chrome_service.py --installed "$trial" --test-tab
python3 "$trial/manage.py" uninstall
```

只有显式指定 `--test-tab`，在未配置图书馆的具名测试实例中才会新建并关闭一个临时标签。现用服务使用 `--installed "$service"`，默认仅验证两次连接，已配置图书馆时还会核对同一页面。卸载后测试目录仍包含该实例的资料。请按本机需要处理，避免分享。项目代码采用 MIT 许可，依赖许可见 THIRD_PARTY_NOTICES.md。
