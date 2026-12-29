# dictate

dictate 是 Linux X11 上的全局语音输入工具，使用已登录的 ChatGPT 网页听写。

**在输入框按 F9 说话，再按 F9 停录。** 你可以切到另一个窗口继续工作。转写完成后，dictate 把文字填回原输入框，发送由你决定。

[下载最新正式版](https://github.com/chelzii/dictate/releases/latest) · [安装与升级](docs/INSTALL.md) · [使用指南](docs/USAGE.md) · [排障](docs/TROUBLESHOOTING.md) · [更新记录](CHANGELOG.md)

![内置悬浮窗主题的录音状态预览，从左到右为经典、浮光、宠物](docs/assets/themes.png)

右键浮窗打开「主题」切换外观。把浮窗拖到屏幕边缘松手，空闲时会收成一个小把手，按 F9 自动展开。[查看停靠与主题设置](docs/USAGE.md#悬浮窗主题)

## 可以怎么用

- **按下就说**。默认开启「按下即录」。按 F9 后，本机开始采集声音，同时在后台准备听写页，不必等浮窗展开。如果提示使用网页麦克风，请等到「正在录音」再说话。
- **切换窗口继续说**。在 A 框停录后，切到 B 框就能开始下一段。不同目标最多用两个听写页并行转写，同一输入框按说话顺序处理。短暂重叠时优先复用已有页面。
- **留住未完成的内容**。网络不稳时仍照常按 F9 停录。若本机已采到声音但转写失败，可在「待处理录音」里重试。已有文字却无法确认原框时，去「待插入文字」核对和复制。

后台回填需要原输入框仍然存在。**看到「已记住输入位置」或「已记住桌面输入位置」后再切换**。网页重建输入框、切换会话或草稿被修改时，请核对原框后再手动插入。[了解回填条件](docs/USAGE.md#点击别处或切到其他网页继续工作)

## 快速安装

目前提供 **Linux X11** 桌面版本，主要在 Ubuntu 验证。需要 Python 3.10+、Google Chrome 118+ 和可使用网页听写的 ChatGPT 账号。Wayland、Windows 和 macOS 尚未适配。

1. 在桌面终端运行 `echo "$XDG_SESSION_TYPE"`，确认输出为 `x11`。安装依赖，包括绘制浮窗所需的 WebKitGTK。

   ```bash
   sudo apt install python3-venv python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1 gir1.2-atspi-2.0 at-spi2-core xclip libpulse0 pipewire-bin fonts-noto-cjk
   ```

2. 从 [Releases](https://github.com/chelzii/dictate/releases/latest) 下载 `dictate-X.Y.Z.zip`，解压并进入含 `scripts/` 的目录。也可以使用 Git 仓库根目录。以当前用户运行检查，处理 `FAIL` 项后再安装。

   ```bash
   python3 scripts/dictate.py doctor
   python3 scripts/dictate.py install
   ```

3. 在 `chrome://extensions` 打开开发者模式，点「加载已解压的扩展程序」，选择**安装器打印的扩展目录**。安装后可以移动或删除解压目录。
4. 在 ChatGPT 网页手动听写一次，允许麦克风访问。运行 `dictate status`，确认 `running` 和 `connected` 都为 `true`。
5. 如需在其他网站切页后回填，先在目标网站点击 Chrome 工具栏中的 **dictate → 为此网站开启后台回填 → 允许**。桌面应用使用系统无障碍接口，支持程度取决于应用。

## 快捷键与恢复

| 当前情况 | 操作 |
| --- | --- |
| 准备说话或正在录音 | F9 开始或结束。单段上限 8 分钟，到时自动转写 |
| 浮窗显示「F8 取消」 | F8 放弃当前段，不自动插入 |
| 浮窗显示「F8 保留录音」 | F8 停止等待网络，稍后从右键菜单重试 |
| 网页没有返回文字 | 先检查专用页有无迟到结果，再选好目标框，从「待处理录音」重试 |
| 有文字但回填失败 | 先核对原框，避免重复。选好目标后按浮窗提示用 F8 插入，或从菜单复制 |

**关闭听写、重启服务或升级都会清空内存中的待办。** 本机录音不会保存成音频文件。网页直接录音模式没有本机录音可供重试。[暂存上限与恢复](docs/USAGE.md#暂存与恢复) · [麦克风设置](docs/USAGE.md#麦克风与收音)

## 更新

已安装 0.3.2 及以上版本的用户，先处理待办，再从新版解压目录运行 `dictate update --source "$PWD"`。**从 0.5.0 或更早版本升到 0.5.1，仍需在 Chrome 手动重新加载一次扩展。** 之后每次安装新版本，扩展都会在空闲时自动重载。旧版本迁移、自定义路径和卸载见 [安装说明](docs/INSTALL.md#更新与旧版迁移)。

## 隐私和使用限制

这是独立开源工具，依赖 ChatGPT 网页的登录状态、页面布局和服务可用性，无需 API 密钥。**语音由 ChatGPT 在线处理**。扩展默认可访问 chatgpt.com，其他网站按需授权。手动粘贴时会尝试恢复剪贴板纯文本，图片和富文本可能丢失。详见 [安全与隐私](SECURITY.md)。

## 开发与验证

| 目的 | 在仓库根目录运行 |
| --- | --- |
| 仅用 Python 标准库检查通用核心 | `python3 scripts/check.py --core` |
| Linux 完整检查，含隔离 Chrome 和可用的虚拟桌面测试 | `python3 scripts/check.py` |
| 从 Git 工作区构建 ZIP 和校验文件 | `python3 scripts/package.py` |

[贡献指南](CONTRIBUTING.md) · [代码结构](docs/ARCHITECTURE.md) · [平台接入](docs/PLATFORMS.md) · [通信协议](docs/PROTOCOL.md) · [测试说明](docs/TESTING.md) · [验收记录](VALIDATION.md) · [路线图](docs/ROADMAP.md) · [MIT 许可证](LICENSE)
