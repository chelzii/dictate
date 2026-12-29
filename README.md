# dictate

Ubuntu X11 上的全局语音输入工具。复用已登录的 ChatGPT 网页听写，在后台录音、转写，再把文字填入开始听写时的网页或桌面输入框。

**F9 开始／结束 · F8 取消／按提示重试 · 可拖动悬浮窗**

[下载最新正式版](https://github.com/chelzii/dictate/releases/latest) · [更新记录](CHANGELOG.md) · [安装与升级](docs/INSTALL.md) · [排障](docs/TROUBLESHOOTING.md)

## 从说话到回填

1. 点进输入框，按 F9 开始讲话。启用“按下即录”时，本机立即启动收音，同时准备 ChatGPT 听写页。
2. 再按 F9 停录。你可以切换窗口、标签页或开始下一段。每段都保留自己的目标。同一输入框按顺序处理，不同目标最多用两个听写页并行转写。
3. 如果原输入框已消失、草稿被改动或目标无法确认，文字会留在右键菜单。选择目标后按提示用 F8 恢复，或从菜单复制。程序不会代发消息。

网页后台回填需要在扩展面板为该网站授权。桌面应用需要提供可核验的无障碍控件。断网时请照常按 F9 停录，本机采集的失败录音可从菜单重试。**退出服务或升级会清空内存里的待办。**

[使用指南](docs/USAGE.md) · [断网与重试](docs/USAGE.md#网络不稳定时怎么用) · [收音设置](docs/USAGE.md#麦克风与收音)

## 快速安装

需要 Ubuntu **X11**、Google Chrome、Python 3.10+、GTK3/PyGObject、xclip 和已登录且可用的 ChatGPT 网页听写。音量条依赖 PipeWire，目前提供 Linux X11 桌面实现，已在 Ubuntu 上验证。Wayland、Windows 和 macOS 尚未适配。

```bash
git clone https://github.com/chelzii/dictate.git
cd dictate
sudo apt install python3-venv python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1 gir1.2-atspi-2.0 at-spi2-core xclip libpulse0 pipewire-bin
```

1. 在项目根目录运行 `python3 scripts/dictate.py doctor`，处理必需的依赖后运行 `python3 scripts/dictate.py install`。安装器会打印独立的扩展目录和 ID。
2. 在 `chrome://extensions` 开启开发者模式，选择“加载已解压的扩展程序”，粘贴安装器打印的目录。旧版用户先停用从源码加载的扩展，切换后重新授权常用网站。
3. 确认 Chrome 里已登录 ChatGPT，并在 chatgpt.com 手动试一次听写以授权麦克风。之后第一次按 F9 会自动在后台打开专用页，无需在扩展面板绑定。
4. 点击目标输入框，按 F9 讲话，再按 F9 等待文字填入。听写进行中按 F8 取消，自动插入失败后按 F8 重试。

装好后可移动或删除源码与解压目录。运行 `dictate paths` 查看生效路径，运行 `dictate status` 检查连接。支持 XDG 目录及自定义安装位置。

完整的安装、更新、卸载步骤见 [安装说明](docs/INSTALL.md)。常见故障见 [排障说明](docs/TROUBLESHOOTING.md)。

## 使用边界

这不是 OpenAI 官方客户端或公开的听写 API。不需要 API 密钥，但依赖 ChatGPT 登录、网页功能与服务可用性。不能保证免费账号长期可用或不限量。录音会交给 ChatGPT 处理，本机不会把音频写入文件。

“按下即录”使用 PipeWire，在按键后把当次录音暂存在内存，收到转写、取消、关闭听写或服务退出时释放。本次录音的临时输入设备（Dictate-…）可能出现在系统设备列表，不修改默认设备。网页通过原有麦克风权限选择它，按原速接收声音。冷启动越慢，停录后可能等得越久。硬件启动仍需时间。右键取消勾选可恢复网页直接录音。本机缺少采集工具时也会退回网页录音，此时请等录音提示，无法使用本机录音重试。

桌面绑定通过系统可编辑控件直接写入。手动按 F8 恢复使用 X11 和 Ctrl+V，发送快捷键后需要核对应用是否接受。旧剪贴板的纯文本会尝试恢复，图片、文件和富文本格式不保证保留。终端、密码框、自绘控件、游戏及其他未验收软件不保证兼容。ChatGPT 页面改版可能需要更新选择器。

## 开发与验证

- 仅使用 Python 标准库检查核心逻辑，运行 `python scripts/check.py --core`。
- 在 Linux 上按 [贡献说明](CONTRIBUTING.md) 准备环境，再运行 `python scripts/check.py`。该命令用隔离配置检查 Chrome 扩展、模拟听写页和可用的虚拟桌面。
- 在 Git 工作区运行 `python scripts/package.py`，生成安装包和校验值。详见 [测试说明](docs/TESTING.md) 和 [验收记录](VALIDATION.md)。

[代码结构](docs/ARCHITECTURE.md) · [平台接入](docs/PLATFORMS.md) · [通信协议](docs/PROTOCOL.md) · [安全与隐私](SECURITY.md)

## 开源与维护

采用 [MIT 许可证](LICENSE)。问题与贡献流程见 [CONTRIBUTING.md](CONTRIBUTING.md)，后续工作见 [路线图](docs/ROADMAP.md)。内部版本用于发布追踪，悬浮窗不展示版本状态。
