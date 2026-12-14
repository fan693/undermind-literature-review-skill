# Google 学术快讯监听服务

这个可选服务把已有订阅发来的新论文加入对应课题的候选台账。普通技能和插件安装不包含它。它不创建、确认、取消订阅，不打开链接或抓取搜索结果，也不修改邮件。仅在本人授权的电脑上运行。首次检查会处理邮箱中仍可找到的匹配快讯。

## 1. 安装独立程序

使用 Python 3.10 以上版本和 Linux 用户级 systemd。无需管理员权限。以下示例从可信源码根目录执行。也可用 `python3 -BS tools/build_scholar_service.py /外部目录` 从干净提交导出独立 ZIP。在输出目录核对可信的摘要后，运行 `sha256sum -c *.zip.sha256` 并解压，将下面的入口改为解压目录中的 `undermind-scholar-mail/manage.py`。

```bash
root="$HOME/.local/share/undermind-scholar-mail"
python3 -IBS tools/scholar-service/manage.py --root "$root" install
scholar_mail() { python3 -IBS "$root/program/manage.py" --root "$root" "$@"; }
scholar_mail status
```

使用独立私有目录，避开仓库、同步盘和符号链接。此时不会读邮件或创建系统服务。一个实例绑定一个邮箱，支持多个课题。第二个实例使用其他根目录，并在安装时加 `--instance work`，后续升级沿用该参数。

## 2. 选择一种邮箱连接

**Gmail**。先在本机 Codex 中登录并授权 Gmail，核对账户。命令读取当前连接的邮箱标识并保存摘要。可用 `--codex` 和 `--codex-home` 指定程序及其配置目录。需要支持 Gmail 工具的 Codex app-server。连接需要重新授权时请在原客户端操作。服务不会发起模型对话。

```bash
scholar_mail bind-gmail
```

**IMAPS**。适用于允许 TLS 和应用密码的服务。用私有编辑器在 Git 和安装目录外新建 `~/.config/imap-account.json`，权限设为 0600，填入以下三项。不要把真实凭据放进命令行、聊天或仓库。使用仅供该邮箱的应用密码。

```json
{"host":"imap.example.org","username":"reader@example.org","password":"REPLACE_LOCALLY"}
```

```bash
scholar_mail bind-imap --host imap.example.org --auth-server mx.example.org \
  --account-file "$HOME/.config/imap-account.json" --folder INBOX
```

连接使用 TLS 993 和只读文件夹，接受 ASCII 账户与文件夹名。请用实际域名替换示例。auth-server 填可信收信服务器在 Authentication-Results 首行分号之前的标识。需要该服务器清除伪造认证头，并提供 Google 域 DKIM 和 DMARC 通过结果。缺少可信认证头的转发信不能自动入账。账户或文件夹变化会阻止继续读取。

## 3. 绑定课题并启用

先确认已订阅 Google 学术快讯。将 query 换成订阅页中的完整原始检索式，filter 选其中有区分度的连续短语，放在长标题可能被截断的位置之前。两个示例会新建独立的待筛课题。

```bash
scholar_mail add --name 湖泊 --query '"lake ecology" OR "lake ecosystems"' \
  --filter 'lake ecology' --project "$HOME/Research/lakes" --init
scholar_mail add --name 湿地 --query '"wetland restoration"' \
  --filter 'wetland restoration' --project "$HOME/Research/wetlands" --init
scholar_mail interval --hours 48
scholar_mail probe
scholar_mail enable
scholar_mail status
systemctl --user list-timers --all 'undermind-scholar-mail*'
```

已有课题省略 `--init`，project 指向同时包含 review.json 和 state.json 的开放扩检目录。固定清单、离线课题、已封存成果不可绑定。名称、查询、课题和台账须各自唯一。probe 仅读取候选邮件的头和计数，eligible 表示可继续验正文。确认信只计入 administrative。若邮件主题无法唯一归属，请检查原始检索式。

周期默认 24 小时，可设 1 至 8760 整数小时。从上次完成时刻起算。首次启用立即检查，以后由用户级 systemd 管理器启动时恢复，到期才访问邮箱。关机错过时在用户管理器下次启动时补查。普通环境常在登录后启动，未登录运行需主机已配置用户常驻。主定时器配合到期日历定时器，重启或重复调用 run 均不会提前读取。失败时短暂重试，连续失败请检查授权、网络、课题权限和用户服务日志。

## 4. 核对、变更与回退

本机 routes.json 保存绑定，data/监听状态.md 提供最近统计、首封论文回执和台账链接。邮件正文只在内存中解析。回执记录摘要和事件键，台账保留论文题名与稳定来源。每个课题独立去重，重放相同通知不会重复添加。新文献须经筛选核读才可引用。身份有歧义时保留待核记录。

变更配置前先运行 `scholar_mail disable`。可用 `scholar_mail notify on` 开启桌面提醒，默认关闭。用 `scholar_mail remove --name 湖泊` 解除本机绑定，台账和远端订阅保留。改完先 probe，再 enable。变更间隔会根据上次成功检查时间重新计算到期时刻。

升级时先 disable，再用新版安装入口向同一 root 运行 install。配置和回执保留。程序有变化时记录输出的 backup 名称。需回退时先 disable，执行 `scholar_mail rollback backup-xxxxxxxxxxxx`。核对 status 和 probe 后重新 enable。卸载用 `scholar_mail uninstall`，移除本实例的服务、定时器和当前程序，保留设置、备份、回执及课题。清除历史数据和撤销外部授权需另行操作。
