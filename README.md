# dictate

**说完就能切换窗口，文字会填回原来的输入框。**

dictate 是一款开源的全局语音输入工具。它借助 ChatGPT 网页听写，把你说的话转成文字，直接填入网页或桌面应用。用已有的 ChatGPT 账号登录即可，无需 API 密钥。

[下载最新版](https://github.com/chelzii/dictate/releases/latest) · [安装指南](docs/INSTALL.md) · [使用指南](docs/USAGE.md) · [常见问题](docs/TROUBLESHOOTING.md) · [更新记录](CHANGELOG.md)

![dictate 的经典、浮光和宠物三种悬浮窗，展示录音计时、音量和快捷键](docs/assets/themes.png)

## 上一段还在转写，下一段就能开口

假设你正在回邮件，突然想到一件要记下来的事。

1. 点进邮件正文，按 <kbd>F9</kbd> 口述回复，说完再按一次停录。
2. 切到笔记应用，点进笔记，按 <kbd>F9</kbd> 口述待办。即使邮件还在转写，也能立即开始。
3. 再按一次 <kbd>F9</kbd> 停录。两段文字分别填入邮件和笔记。你可以留在笔记里，稍后再检查并发送邮件。

## 主要功能

- **按下即录**。本机开始收音的同时，dictate 在后台准备听写页。即使网页还在加载，也可以说完短句就停录。
- **原位回填**。看到浮窗提示已记住输入位置后，就可以切换窗口。文字会插入开始听写时的光标位置。选中一段文字再听写，可以直接替换选区。
- **连续听写**。上一段还在转写，就能开始下一段。不同目标可以并行处理，同一输入框按说话顺序写入。空闲的听写页会自动复用。
- **断网恢复**。网络中断时，已采集的声音暂存在内存里。恢复连接后继续处理，失败的录音可以从菜单重试。已转写但未能填入的文字可以单独找回。
- **贴边浮窗**。拖到屏幕边缘，空闲时自动收起，按 F9 展开。右键「外观」可切换经典、浮光或宠物主题，也可以[自定义主题](docs/USAGE.md#自定义主题)。

## 快速开始

当前运行环境为 Linux X11、Google Chrome 118+ 和 Python 3.10+。需要一个能使用 ChatGPT 网页听写的账号。[查看系统依赖和安装步骤](docs/INSTALL.md#环境)

1. [下载并解压发布包](https://github.com/chelzii/dictate/releases/latest)，在解压目录运行 `python3 scripts/dictate.py doctor`。处理必需的依赖后，运行 `python3 scripts/dictate.py install`。
2. 打开 `chrome://extensions`，启用开发者模式，点击「加载已解压的扩展程序」，选择安装器打印的扩展目录。
3. 在 ChatGPT 网页手动听写一次，允许使用麦克风。要在其他网站切页后回填，请在目标网站打开 dictate 扩展，点击「为此网站开启后台回填」。

| 你想做什么 | 操作 |
| --- | --- |
| 开始或结束录音 | 按 <kbd>F9</kbd>，单段最长 8 分钟 |
| 取消当前听写 | 浮窗显示「F8 取消」时按 <kbd>F8</kbd> |
| 保留录音，稍后重试 | 看到「F8 保留录音」时按 <kbd>F8</kbd>，之后选好目标框，右键浮窗打开「待办」 |
| 找回没填进去的文字 | 右键打开「待办」里的“待插入文字”，核对原框后复制，或按浮窗提示用 <kbd>F8</kbd> 重新插入 |

## 使用前须知

- **回填取决于目标应用。** 网页需要站点授权，桌面应用需要提供可识别的文本控件。原框消失、草稿被修改或会话无法确认时，dictate 会保留文字供你核对。也可开启「只复制，不自动粘贴」。
- **转写需要联网。** 语音交给 ChatGPT 网页在线处理。本机录音只暂存在内存里，关闭听写、重启服务或升级前请先处理待办。网页直接录音模式没有可重试的本机副本。

[网页回填](docs/USAGE.md#点击别处或切到其他网页继续工作) · [桌面应用](docs/USAGE.md#桌面软件与微信) · [断网与重试](docs/USAGE.md#网络不稳定时怎么用) · [麦克风设置](docs/USAGE.md#麦克风与收音) · [更新与迁移](docs/INSTALL.md#更新与旧版迁移) · [安全与隐私](SECURITY.md)

## 参与开发

欢迎[反馈问题](https://github.com/chelzii/dictate/issues)或[提交改进](CONTRIBUTING.md)。在仓库根目录运行 `python3 scripts/check.py --core` 即可用 Python 标准库检查听写核心。

[架构说明](docs/ARCHITECTURE.md) · [平台接入](docs/PLATFORMS.md) · [通信协议](docs/PROTOCOL.md) · [测试说明](docs/TESTING.md) · [验收记录](VALIDATION.md) · [路线图](docs/ROADMAP.md) · [MIT 许可证](LICENSE)
