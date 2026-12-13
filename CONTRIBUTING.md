# 参与开发

欢迎提交兼容性修复、文档改进和可复现的测试。安全或隐私问题请按同目录的 [安全说明](SECURITY.md) 私下联系维护者。

## 准备变更

1. 先用合成数据描述预期行为、实际结果和最小复现步骤。说明操作系统、Python、Node.js 以及相关工具版本。
2. 从当前主分支创建独立分支。提交前核对 Git 作者与提交者邮箱。需要隐藏个人邮箱时，使用 [GitHub 提供的 noreply 地址](https://docs.github.com/en/account-and-profile/how-tos/email-preferences/setting-your-commit-email-address)，确认命令行和网页端的设置。
3. 只提交有权按项目 MIT 许可证分发的材料。导入外部代码时标明来源、许可和所需归属。依赖变更同时核对上游许可、版本、安装哈希及 [第三方声明](THIRD_PARTY_NOTICES.md)。
4. 请使用虚构题录、临时目录和可公开的测试页面。不要附带工作区标识、真实台账、登录信息、论文、签名链接、个人路径或完整的浏览器记录。

## 运行检查

在源码根目录按 README 准备 Python 3.12 开发环境及文档工具。依赖准备好后，以下回归可离线运行。

```bash
python -B scripts/review.py doctor --require tests
python -B -m unittest discover -s scripts/tests -v
python -B -m unittest discover -s tools/tests -v
git diff --check
git diff --cached --check
```

提交后，在有完整历史的源码仓库运行 `python3 -BS tools/check_public_history.py`，然后从干净提交执行 `python3 -BS scripts/review.py dist build dist`。提交历史检查仅覆盖本地可达的提交与标签元数据。另行检查文件、构建产物和发布日志中的个人信息与凭据。

- 调整台账或计划时，验证旧版状态查询、引用键和重建索引。读取历史课题应保留原文件。
- 调整分发逻辑时，测试技能包和插件包的清单、许可文件、升级与回滚。验证实际宿主缓存的可选方法见 README。
- 提交合并请求时说明适用场景、变更范围、验收结果和未覆盖环境。兼容性有变化时写明迁移与回退步骤。
