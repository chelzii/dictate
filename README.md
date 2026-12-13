# dictate

Ubuntu X11 上的全局语音输入工具。复用已登录的 ChatGPT 网页听写，在后台录音、转写，再把文字粘贴到当前网页或桌面软件的输入框。

**F9 开始／结束 · F8 取消／重试插入 · 可拖动悬浮窗**

![录音接近上限时的悬浮窗](docs/assets/floating-limit-warning.png)

## 能做什么

- 在常规网页输入框和桌面输入框中使用；Linux 微信输入框有真实验收记录。
- 专用 ChatGPT 页面在后台工作，正常听写无需切换页面；Chrome 未运行时由本机服务启动。
- 悬浮窗显示启动、录音计时、音量、转写和错误，支持拖动、复制结果与最近转写。
- 把浮窗拖到屏幕任意一边松手，空闲时会收成一个小把手。按 F9 自动展开，转写完成约 1 秒后收回。单击把手临时展开 3 秒，右键打开菜单，直接拖回屏幕中间取消停靠。开启“空闲时自动隐藏”会连把手一起隐藏。
- 右键关闭听写会取消任务、释放录音、关闭专用页面和悬浮窗；保留轻量 F9 监听以便再次唤醒。
- 可选提示音、空闲自动隐藏、停顿 3 秒自动结束。单次录音最多 8 分钟，到点自动转写。
- 转写中按 F8：这段文字不会填入；ChatGPT 稍后返回的结果会在后台自动从专用页清除，并以「［已取消］」放入右键「最近转写」，需要时可复制找回。F8 后马上按 F9 会自动排队，清除完成后开始录音。
- 转写时显示等待时长和网页返回进度。未返回文字时，下次 F9 会打开新页，避免迟到的旧结果混入新一段。
- 专用页的手动草稿会保留在原处。空闲时按 F8 可解除有草稿页面的绑定，下一次 F9 打开新页。
- 粘贴前检查窗口和焦点。若开始时 Chrome 在前台，也会检查原标签是否仍处于选中状态。只触发粘贴，不自动按回车发送。
- 自动插入失败时，重新点击目标输入框并按 F8 可重试；成功后不会再次重复插入，文字仍保留在最近转写中。

## 快速安装

需要 Ubuntu **X11**、Google Chrome、Python 3、GTK3/PyGObject、xclip 和已登录且可用的 ChatGPT 网页听写。音量条依赖 PipeWire；当前不支持 Wayland。

```bash
git clone https://github.com/chelzii/dictate.git
cd dictate
sudo apt install python3-venv python3-gi gir1.2-gtk-3.0 xclip pipewire-bin
```

1. Chrome 打开 `chrome://extensions`，开启开发者模式，选择“加载已解压的扩展程序”，加载 `dictate/extension` 文件夹。
2. 复制该扩展的 ID，执行 `python3 scripts/dictate.py install --extension-id YOUR_EXTENSION_ID`。这一步安装到当前用户，无需 sudo。
3. 确认 Chrome 里已登录 ChatGPT，并在 chatgpt.com 手动试一次听写以授权麦克风。之后第一次按 F9 会自动在后台打开专用页，无需在扩展面板绑定。
4. 点击目标输入框，按 F9 讲话，再按 F9 等待文字填入。听写进行中按 F8 取消；自动插入失败后按 F8 重试。

完整的安装、更新、卸载步骤见 [安装说明](docs/INSTALL.md)。常见故障见 [排障说明](docs/TROUBLESHOOTING.md)。

## 使用边界

这不是 OpenAI 官方客户端或公开的听写 API。不需要 API 密钥，但依赖 ChatGPT 登录、网页功能与服务可用性；不能保证免费账号长期可用或不限量。录音会交给 ChatGPT 处理，项目本身不保存音频。

桌面输入使用 X11 和 Ctrl+V。“已执行粘贴”表示发送了快捷键，目标应用可能不接受。转写期间请保持目标窗口、输入框及光标，同一窗口或标签内的部分控件变化无法可靠识别。旧剪贴板的纯文本会尝试恢复，图片、文件和富文本格式不保证保留。终端、密码框、自绘控件、游戏及其他未验收软件不保证兼容。ChatGPT 页面改版可能需要更新选择器。

## 开发与验证

先按 [贡献说明](CONTRIBUTING.md) 准备开发依赖。

```bash
python3 scripts/check.py
python3 scripts/package.py
```

快速测试使用临时无头 Chrome、模拟 ChatGPT 页面和虚拟录音设备，不能替代真实在线验收。既有真实测试的范围与结果见 [验收记录](VALIDATION.md)；重跑方法见 [测试说明](docs/TESTING.md)。打包输出为 `dist/dictate-X.Y.Z.zip`，包含源码和使用文档，不包含测试数据。

[性能与兼容性分析](docs/PERFORMANCE.md) · [架构与目录](docs/ARCHITECTURE.md) · [安装说明](docs/INSTALL.md) · [排障说明](docs/TROUBLESHOOTING.md) · [测试说明](docs/TESTING.md)

## 开源与维护

采用 [MIT 许可证](LICENSE)。问题与贡献流程见 [CONTRIBUTING.md](CONTRIBUTING.md)，后续工作见 [路线图](docs/ROADMAP.md)。内部版本用于发布追踪，悬浮窗不展示版本状态。
