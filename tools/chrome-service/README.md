# 可选的研究浏览器服务

需要在 Linux 图形桌面频繁使用 Chrome DevTools MCP 时，可让 systemd 在登录桌面时启动用户服务。首次调用浏览器工具时会自动打开一个专用 Chrome 窗口。新连接复用该浏览器，关闭窗口后可在下一次调用时重新打开。普通技能、离线查账和导出文稿都可以独立使用。

## 安装前

- 使用普通用户的 Linux 桌面，需有活动的 systemd 用户会话、`graphical-session.target` 及 `/run/user/<UID>`。准备好 Google Chrome、Node.js 22.12 或更新版、npm 和 Python 3.10 以上。建议 Python 3.11 以上，3.10 自动编辑 Codex 配置需要已有的 tomli 或 toml 模块。
- 只在可信电脑上启用。服务能控制研究窗口中的所有标签页，同一用户身份下的其他本机程序也能访问服务。多个 Codex 会话共享这些标签页，操作前先核对页面编号。请避免在研究窗口打开无关的私人页面。
- 服务使用独立的持久化资料目录。首次使用时，在研究窗口自行登录学术网站和馆藏系统。不会导入日常浏览器的 Cookie 或密码。站点登录过期、验证码和订阅授权仍由本人完成。
- [Chrome 对现有会话的连接授权](https://developer.chrome.com/blog/chrome-devtools-mcp-debug-your-browser-session)仍然有效。这个服务通过 Chrome DevTools MCP 启动[独立的浏览器配置](https://developer.chrome.com/blog/remote-debugging-port)，使用管道和私有 Unix 套接字，避免开放 TCP 调试端口。

## 安装并连接 Codex

从本目录执行。初次安装需联网，以锁文件校验并安装 chrome-devtools-mcp 1.16.0。运行时直接使用已安装版本。

```bash
python3 manage.py install --codex
python3 manage.py status
```

默认安装在 `~/.local/share/undermind-review-chrome`。可在安装时用 `--root /绝对路径` 指定 Git 仓库外的独立目录。以后从安装目录调用其中的 `manage.py` 即可。目录和套接字仅限当前用户访问。安装不需要 sudo，不改开机登录设置。

`--codex` 会把当前用户的 `chrome-devtools` 入口切换到新服务，影响其他使用该入口的项目。已有简单命令时只替换命令行，保留原值以便卸载恢复。自定义参数或停用的配置需手动检查。省略该选项可单独安装服务，自行将 MCP 客户端的 stdio 命令设为安装目录内的 `connect`，不传参数。不要同时选用插件的 `--autoConnect` 入口，否则仍可能请求连接日常浏览器。

重新打开 Codex 后使用 `chrome-devtools` 的 `list_pages` 验证。服务只转发工具调用，不共享编辑器根目录。需要文件操作时使用安装目录内的 `workspace/`。使用 `systemctl --user status undermind-review-chrome.service` 查看状态。若找不到服务端，连接会直接停止。恢复服务后重新连接。

## 其他客户端

同机支持 MCP stdio 的客户端可以共用 `connect`，无需启动 Codex。Claude Code 可用 `claude mcp add --scope user --transport stdio chrome-devtools -- /安装目录/connect`。VS Code 在用户级 `mcp.json` 的 `servers` 下添加同名服务，`type` 为 `stdio`，`command` 为绝对路径，`args` 为空数组。使用 pi 的 MCP 桥接扩展时，保留该扩展原有的服务名和其他配置，把 Chrome 的命令改为同一个入口并清空旧启动参数。请勿覆盖已有同名服务。

服务集中启用 Chrome DevTools MCP 的敏感网络头脱敏选项。它仅遮盖部分字段，页面和请求正文仍可能包含私人数据。浏览器文件工具共用服务目录内的 `workspace/`。客户端本身的工具确认设置继续生效。

## 暂停、恢复和卸载

停止或卸载会关闭专用浏览器，先保存研究窗口中的未提交内容。暂停后保留 Codex 的专用入口，恢复后即可再次使用。

```bash
systemctl --user disable --now undermind-review-chrome.service
systemctl --user enable --now undermind-review-chrome.service
```

从安装目录运行 `python3 manage.py uninstall` 即可取消自启并移除服务，保留 `profile/` 和 `workspace/`。若安装时使用了 `--codex`，卸载器会尝试恢复原有命令，发现冲突时停止。恢复旧入口后，连接日常浏览器会按 Chrome 的规则请求授权。请勿将整个安装目录打包或放入版本库。

## 本地检查

在独立仓库根目录执行 `python3 -B -m unittest discover -s tools/tests -v`。从本目录单独执行 `node --test test_bridge.mjs` 可检查多个客户端的请求和取消是否隔离。上述测试使用模拟数据。

本工具随项目以 MIT 许可提供。浏览器和 npm 依赖各自遵守上游许可，详见仓库的 THIRD_PARTY_NOTICES.md。
