# 测试说明

## 无桌面核心检查

在仓库根目录运行 `python scripts/check.py --core`。Python 3.10 及以上即可。检查脚本用 `-S` 禁用第三方包，验证版本、Native Messaging 主机名、消息分帧、收音质量、任务乱序返回、失败录音和平台导入边界。CI 在 Linux、macOS 和 Windows 上运行这一组检查。非 Linux 系统直接运行 `scripts/check.py` 也只执行这组检查。

完整集成测试仍在 Linux X11 上进行。下面的测试都使用独立环境，真实在线验收章节另有说明。

## 异常恢复回归

自动测试覆盖原地址替换导航记录、复用空输入框时切换会话标识、用户在核验期间继续输入、页面撤销已写文字、已打开麦克风但网页启动停滞，以及传送断开时与停录重叠。使用隔离 Chrome、模拟网页和虚拟音频，不访问真实聊天。另验证短录音保留、按字节计算容量、待插入文字跨历史滚动、按编号标记已处理、收缩把手提示和提示音进程回收。

## 连续听写回归

运行下方自动检查即可覆盖并发。测试扩展在独立 Chrome 配置中加载，使用虚拟音源和受控听写网页。检查短时重叠无新页、自动创建备用页、第三段排队、取消排队或录音、乱序回填、同框顺序和空闲回收。另用 Xvfb 的真实 GTK 输入框验证同框追加和焦点保持。模拟断开本机连接时检查两个任务的录音归属。

手工检查时请使用测试草稿。先在 A 录完一段，切到 B 立刻开始下一段。确认 B 录音时显示后台段数，两个输入框各自收到结果。再试关闭 A 的专用页，检查 B 是否继续收音，A 能否单独重试。勿在真实联系人会话里做试写。

扩展回归还验证以下场景。用户编辑备用页时保留草稿，丢失主页面时接管空闲备用页，过期的面板取消操作不影响其他录音。长录音测试让网页先显示不完整的内容，再补齐并恢复听写按钮，检查只有正式结果会写入输入框。单元测试验证预览仅可复制、重复菜单更新被合并、队列容量和后端错误相互独立。

## 自动检查

开发环境准备见 [CONTRIBUTING.md](../CONTRIBUTING.md)，然后运行：

```bash
python scripts/check.py
```

包括 Python 编译、单元测试和 `tests/integration/browser/smoke.mjs`。需要 Google Chrome、Node 22+；不依赖真实 ChatGPT 账号。模拟页面覆盖开始/结束、插入、不发送聊天、取消、选区保护、contenteditable、录音上限和草稿保护。

单元测试还覆盖断线恢复、音量采样中断、关闭时清除排队命令、连续粘贴与剪贴板恢复、历史记录复制、安装回退和发布包。浏览器回归使用模拟本机端口检查迟到启动、跨段结果、输入保护、录音闹钟、切换标签及关闭时的草稿保护。CI 只运行隔离检查。

网络回归只在临时 Chrome 配置中执行。测试替换扩展内的站点检查请求，覆盖浏览器在线时的连接超时、503、恢复后的原页重试、等待上限，以及正常路径没有额外检查。单元测试和浮窗测试覆盖 F8 保留录音、后台任务独立恢复和恢复后的正常取消。

用浏览器的 Fetch 测试接口模拟导航失败，在测试扩展中切换联网状态，检查提交前断线、提交后网页重试、重试时取消、无关按钮保护和重试上限。单元测试另核对音频部分写入后的重放字节、麦克风释放、连接中断时继续录音和多段失败录音保留、重试中取消和释放。

失焦回填回归使用浏览器实际鼠标事件点击空白处，还会切换输入框、移动选区、切换标签页和离开 iframe。检查原写入位置、另一个框的焦点与选中内容、编辑器拒绝写入和节点替换。

启动超时回归让第一次网页录音点击无响应，验证在同一隐藏标签中只自动重连一次。空结果回归还会检查重试后文档标识变化、标签数不增加、原输入框只收到一次写入。浮窗测试模拟实际点击并核对发出的录音编号。跑长录音时可在隔离 PipeWire 中输入按秒切换频率的测试音，分别在网页首次录音与重放阶段用 MediaRecorder 核对音段顺序、数量和首尾。虚拟环境须禁用实体设备枚举。先核对默认输入及设备列表，确保仅有虚拟输入和空输出，再启动测试。不要使用日常桌面的私人录音。

## 桌面快捷键与浮窗

安装 Xvfb、xclip、系统 GTK 3 和 WebKitGTK 4.1 后，`scripts/check.py` 自动增加两项独立虚拟桌面测试。`python tests/integration/desktop/desktop_keys.py` 使用实际 GTK 输入框和 XTest 按键，模拟扩展交付结果，验证 F8 取消、长按 F9 和松手重试。没有桌面依赖时检查脚本会明确显示跳过。

桌面绑定测试需要 `dbus-run-session` 和 `gir1.2-atspi-2.0`。检查脚本会创建独立总线和临时运行目录。微信会话保护单元测试在 `tests/unit/platforms/linux/test_desktop.py` 中，使用模拟控件，不会访问真实会话。浏览器重载测试只在临时配置中启用开发者模式，核对标签数量、文档标识、草稿保护和模拟闲置后的复用。

### 浮窗贴边

在已安装 python-xlib、系统 GTK 3、WebKitGTK 4.1 和 Xvfb 的环境运行 `python tests/integration/desktop/docking.py`。测试使用独立虚拟屏幕和临时缓存，实际拖动 GTK 窗口，验证四边停靠、展开和收回、键盘焦点、重启恢复、重新拖动、错误重试与自动隐藏。菜单测试还检查主题切换和选项保存请求。无需登录或麦克风。

## 真实在线验收

原有在线脚本会移动 Chrome 的录音流。运行这些脚本前请先关闭“按下即录”，避免与脚本的测试音频路由冲突。按下即录的隔离测试使用独立音频服务和合成测试音，不能通过移动日常桌面的录音流模拟。

在可用 X11 桌面安装并初始化扩展。准备已知中文 WAV 和测试依赖：

```bash
python3 -m pip install --target tests/.deps python-xlib==0.33 pulsectl==24.12.0 pillow
export DICTATION_TEST_SPEECH=/absolute/path/to/known-mandarin.wav
python3 tests/manual/real/run-acceptance.py
```

语音应包含“今天下午三点开会，请提前准备会议资料”等预期内容，具体关键词见 harness.py。测试会操作真实窗口、键盘和虚拟麦克风，单独运行，不能与日常电脑输入并行。

该目录的 run-menu-options.py、run-sleep-wake.py、run-floating-panel.py、run-latency-bench.py 分别检查菜单、关闭唤醒、拖动和耗时；run-record-limit.py 默认测试完整 480 秒，可传入较短的秒数。生成的 JSON、截图和旧机器相关 legacy 脚本不公开提交。

## Chrome 启动检查

```bash
python3 tests/integration/browser/launch/run-launch-chrome.py
```

另需 Xephyr、已安装本机服务和 tests/.deps。使用嵌套 X 会话、临时 Chrome 配置和独立 socket，通过调试接口加载 extension/，验证启动与重放按键。临时配置没有 ChatGPT 登录，不能据此证明真实冷启动转写。

历史真实验收及各次隔离测试的范围见 [VALIDATION.md](../VALIDATION.md) 和 [历史仓库检查](REPOSITORY-CHECKS.md)。

## 隔离安装生命周期

```bash
python3 tests/integration/installation/install-lifecycle.py --dependency-venv /path/to/dependency/venv
```

需要 Xvfb、Chrome、Node、GTK 3、WebKitGTK 4.1 和包含运行依赖的 Python 环境。自动检查会在依赖齐全时调用此测试。测试使用临时 HOME、独立 socket 和虚拟桌面，验证自定义路径、重复安装、移动源码后更新、失败回退、桌面自启动、真实 Chrome 连接与卸载保留设置。临时 Chrome 配置不会登录 ChatGPT。测试复用 Python 依赖，不包括从零安装系统包。

自动重载用例先连接真实 Chrome，随后在临时安装中更新到测试版本 `9.9.9`，等待 `connected` 为真且 `extensionVersion` 与测试版本一致。此用例覆盖已支持自动重载的扩展，不覆盖第一次从旧扩展手动迁移。

## 真实页面适配器

`python3 tests/manual/real/run-page-adapter.py` 另需已连接的 Kimi WebBridge（本机 10086）、已登录 ChatGPT 和上述语音依赖。它在自己创建的页面中验证真实转写、清理和取消，结束关闭自己的页面；不发送聊天消息。DOM 探测的耗时不等同于端到端桌面插入耗时。

兼容性与等待优化的分析和覆盖范围见 [PERFORMANCE.md](PERFORMANCE.md)。无头回归使用焦点模拟和关闭背景定时器节流，以稳定测试浏览器编辑和 frame 焦点规则；真实页面验收使用普通 Chrome。

## 转写中取消

`python3 tests/manual/real/run-cancel-transcribing.py` 使用真实 F9/F8、已知语音和 GTK 目标输入框，在结束录音后的不同时刻按 F8（含 F8 后立即 F9）。取消的文字不填入，后台记录 `discarded`。清理成功（`cleared`）后复用原页，没有收到文字（`empty`）时换页。新一段只填入一次。

隔离回归（smoke）覆盖：迟到结果原页清除并保留可找回记录、F8 后立即 F9 排队、录音中取消、转写中手动编辑的保护，以及空闲 F8 处理旧草稿。
