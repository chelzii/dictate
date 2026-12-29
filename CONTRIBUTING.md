# 参与开发

## 开发环境

核心检查只要求 Python 3.10+。完整回归还需要 Node 22+ 和 Google Chrome，桌面目标为 Ubuntu X11。先装好[运行依赖](docs/INSTALL.md#环境)，再准备隔离桌面测试环境。

```bash
sudo apt install xvfb dbus-daemon libatk-adaptor
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[audio,test]'
python scripts/check.py
```

GTK 3、WebKitGTK 4.1 和 AT-SPI 使用系统 Python 的 GI 绑定。完整检查使用临时 Chrome 配置和模拟听写页面，无需登录 ChatGPT。请核对输出中的 `SKIP`，确认本轮实际执行了哪些桌面检查。

## 代码边界

核心逻辑和协议测试可直接运行 `python scripts/check.py --core`。系统依赖放在相应的平台目录，额外的硬件与应用判断放在设备或应用模块。参考 [平台接入](docs/PLATFORMS.md)。涉及扩展与本机契约的变化请同步更新 [通信协议](docs/PROTOCOL.md)。新增源码先纳入 Git，再验证打包清单。

## 修改与提交

- 一次提交聚焦一个功能或修复，说明触发场景、行为变化和验证范围。
- 修改安装路径或消息协议时保留兼容或提供迁移步骤。
- 不提交账号、音频、原始转写、运行日志或完整桌面截图。
- UI 不展示版本状态；内部版本用于 Chrome 和发布追踪。
- 有真实在线验收时，说明环境与测试范围，避免把模拟页面测试描述为真实转写。

安装修改需覆盖首次安装、重复安装、升级失败恢复和卸载。听写流程变化需验证开始/结束、取消、关闭后唤醒和插入保护。真实桌面测试单独运行，见 [测试说明](docs/TESTING.md)。

## 发布

同步 `extension/manifest.json`、`pyproject.toml` 和 `package.json`，在 CHANGELOG.md 顶部新增以版本号开头的二级标题和用户可读的更新说明。开发提交应及时推送对应分支。每个正式版本在 main 分支保留一个可追溯的发布提交及带注释的版本标签。

```bash
python scripts/check.py
python scripts/package.py
version=$(node -p "require('./package.json').version")
python scripts/check-version.py --tag "v$version" --notes "dist/release-notes.md"
(cd dist && sha256sum -c "dictate-$version.zip.sha256")
git status --short
git diff --check
```

检查暂存内容和隐私边界，提交后同步 main。确认 GitHub 的 Checks 通过，且本地工作区干净，标签再指向已验证的同一提交。

```bash
git push origin main
gh run list --workflow check.yml --limit 3
git tag -a "v$version" -m "dictate $version" main
git push origin "v$version"
gh run list --workflow release.yml --limit 3
gh release view "v$version"
```

版本标签触发 Release 工作流，重新检查、构建并上传 ZIP 与 SHA-256 文件，发布说明取自对应版本的 CHANGELOG 条目。发布后核对远端提交、标签和下载文件的校验值。若工作流失败，先检查运行日志，避免覆盖已公开的标签。
