# 平台接入

目前只有 Linux X11 桌面实现，主要验收环境为 Ubuntu。Windows、macOS 和 Wayland 均未提供桌面适配。核心测试只验证 Python 逻辑。

## 从哪里开始

`native/dictate/platforms/__init__.py` 在启动命令时选择平台。新增系统时，在这里注册已有实现，并将系统依赖限定在对应平台。仅导入 CLI、配置、协议和核心模块时不应探测设备、创建目录或初始化桌面。

| 工作 | 当前 Linux 实现 | 新平台需要提供的行为 |
| --- | --- | --- |
| 启动和安装 | `paths.py`、`install.py`、`doctor.py` | 用户目录、浏览器通信注册、权限检查、登录启动、升级回滚和卸载 |
| 事件循环 | `runtime.py`、`hotkeys.py` | 监听热键，向 `Controller` 传递按键、面板与扩展消息，按 `deadlines()` 唤醒并执行 `tick()` |
| 本机录音 | `audio.py` | 及时采集默认输入，建立可单独重建的网页音频输入，驱动 `pump_mic`，重试只回放已有 PCM |
| 目标与粘贴 | `desktop.py`、`clipboard.py` | 绑定原控件，核验原内容、选区与会话，支持手动恢复 |
| 界面和通信 | `panel.py`、`overlay.py`、`bridge.py` | 展示状态、接收操作，在 Chrome 与服务之间中继消息。Linux 使用 GTK 3 和 WebKitGTK 4.1 |

`platforms/interfaces.py` 中的 `DesktopHooks`、`Microphone` 与 `Editor` 给出控制器需要的操作。平台运行时继承 `core.controller.Controller`，提供配置与缓存目录、面板和音量计。面板实现 `alive`、`send`、`close` 和重新启动回调 `on_spawn`。音量计实现 `refresh` 和 `stop`，将采样通知交给 `on_level`。文件描述符、系统句柄与事件等待机制由平台管理。

### 浮窗与主题

Linux 使用 GTK 管理键盘焦点、拖动和贴边，用 WebKitGTK 加载本地 `web/host.html`。主题通过 `mount`、`update` 和 `destroy` 接收窗口提供的状态。新平台可以复用内置主题及 `theming.py` 的选项解析，需要自行实现本地页面加载、尺寸回报和指针交互。浮窗页面和 Chrome 中的听写网页各自独立。

## 需要保持的行为

- F9 先启动采集，再等待网页。停录后可以继续采下一段。网页直接录音模式需要等待网页提示，不具备本地录音恢复能力。
- 录音缓冲为 48 kHz 单声道 16 位 PCM。新平台负责将设备格式转换到该格式。麦克风硬件判断与系统音量读取留在输入适配层。
- 桌面目标用 `order_key` 标识需要顺序交付的任务。扩展只比较这个值。只有持有原控件的桌面端能决定能否写入，不能凭分组标识回填。写入较慢时由工作线程执行，主循环继续收音。
- 新应用专有校验放在平台的 `apps/` 目录。设备路由规则放在 `devices/`，例如按 reSpeaker 的 DSP 路由选择通道。普通麦克风无需安装该设备工具。

先跑 `python scripts/check.py --core`，再为实际平台加入隔离测试。桌面支持需要单独验证安装、权限、热键、录音、失焦回填、断网恢复与卸载。现有测试入口见 [测试说明](TESTING.md)。
