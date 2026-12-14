# 重庆大学同学安装指南

这是一份独立维护的文献综述技能包。下载和解压后无需访问代码仓库。请用自己的学校账号访问[重庆大学图书馆](https://lib.cqu.edu.cn/index)。安装包不含账号、Cookie 或订阅权限。请勿分享自己的浏览器目录、安装后的个人配置、台账或受限全文。

## 1. 安装技能

使用 Linux 或 WSL，准备 Python 3.10 或以上版本和能加载技能的客户端。在解压后的 `undermind-cqu` 文件夹打开终端。请先与提供者核对外层 ZIP 的 SHA-256。再执行以下命令，检查包内文件并安装到当前用户的 Codex 技能目录。

```bash
sha256sum -c SHA256SUMS && python3 -IBS install.py
```

只装技能不会启动 Chrome、配置邮箱或更改客户端连接。默认安装到 `$CODEX_HOME/skills/undermind-literature-review`，未设置 CODEX_HOME 时使用 `~/.codex/skills/undermind-literature-review`。可加 `--target "/已有技能根目录/undermind-literature-review"`。安装后重开客户端会话。

已有不同版本时，安装器会拒绝直接覆盖。先执行 `python3 -IBS install.py --preview`，核对路径和版本，再用 `python3 -IBS install.py --expect 实际的before.digest值`。自选路径的每一步都带上相同的 `--target`。保留输出中的 backup 备份目录。原有课题放在安装目录之外。

## 2. 任选一种馆藏连接

**已有日常 Chrome 连接**。在自己的 Chrome 登录重庆大学图书馆，保留原标签。客户端需要已具备浏览器操作能力并能附加该窗口。跳到第 3 步即可。

**独立研究 Chrome**。适合 Linux 图形桌面，需要 systemd 用户会话、Google Chrome、Node.js 22.12 或更高版本及 npm。首次联网安装依赖。使用 Codex 且希望自动配置浏览器时，先确保已有自己的 Codex 配置，推荐 Python 3.11 以上。Python 3.10 需要已有 tomli 或 toml。执行以下命令前，请确认同意让该客户端控制独立研究窗口。

```bash
python3 undermind-review-chrome/manage.py install --preset cqu --codex
```

如果只装研究服务，去掉 `--codex` 后执行一次，并按[客户端接入说明](undermind-review-chrome/README.md#接入客户端)选择 Codex、Claude Code、pi 或 VS Code。不要同时启用另一条同名的浏览器连接。普通 WSL 终端不自带本服务要求的 Linux 图形桌面。已有研究服务时按[切换预设说明](undermind-review-chrome/README.md#重庆大学图书馆预设)处理。

登录图形桌面后研究窗口会尝试自动打开图书馆。首次请本人在研究窗口登录。登录过期或需要验证时在原页完成，不向助手发送密码或验证码。检查默认目录下的服务和标签定位。

```bash
service="$HOME/.local/share/undermind-review-chrome"
python3 "$service/manage.py" status
python3 "$service/manage.py" locate-library --preset cqu
```

预期返回 `located` 和 `https://lib.cqu.edu.cn`。定位只确认页面来源，还要看到实际馆藏检索入口。遇到 403 或访问限制时停止请求，按学校要求检查访问方式或联系图书馆。若正在认证、已有其他内容或找不到目标页，请先保留现场，核对研究窗口和客户端连接。重连后再定位。

## 3. 让助手开始

> 用 $undermind-literature-review 复用重庆大学图书馆的弘深搜索，按这个 DOI 核对题名、年份和全文权限。在同一标签页操作，只把允许下载的版本保存在本机。

将 DOI 或论文题名附在这句话后。也可以只给研究主题，让助手多库检索后按需补全文。每次只处理获准使用的文献，遵守馆方与出版商的访问规则。

技能目录中的 `references/cqu.md` 说明检索和验收流程。普通检索使用 Python 标准库。正式文稿导出另需安装依赖，见 `references/v2.2.md`。停止服务或切换学校前保存研究窗口中的工作，见[暂停与卸载](undermind-review-chrome/README.md#验证暂停和卸载)。服务卸载会保留本机登录资料。
