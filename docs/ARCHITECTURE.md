# 架构与目录

```mermaid
flowchart LR
    K[全局 F9 / F8] --> D[本机 daemon]
    D <--> H[GTK 悬浮窗]
    D <--> B[Native Messaging bridge]
    B <--> E[Chrome 扩展]
    E <--> C[后台 ChatGPT 专用页面]
    D --> M[录音期间的 PipeWire 虚拟麦克风]
    M --> C
    D --> P[X11 焦点检查与剪贴板粘贴]
    P --> I[目标输入框]
    E --> T[已授权网页的文档与选区校验]
    T --> I
```

## 目录

- extension/background/index.js：听写主流程、上限、取消、专用页面和通信。
- extension/content/：ChatGPT 页面适配及网页插入保护。
- extension/popup/：扩展初始化与诊断面板。
- native/dictate/daemon.py：单事件循环与会话协调。
- native/dictate/hotkeys.py：按键默认值及目标焦点规则。
- native/dictate/clipboard.py：纯文本剪贴板访问。
- native/dictate/audio.py：F9 触发的系统麦克风采集、内存队列、临时 PipeWire 输入源及传统模式音量检测。
- native/dictate/panel.py、overlay.py：悬浮窗进程及 GTK UI。
- native/dictate/config.py：共享运行路径和默认配置。
- native/dictate/protocol.py、bridge.py：JSON 行和 Chrome 长度前缀消息。
- native/dictate/install.py、doctor.py、cli.py：安装事务、只读诊断和命令。
- scripts/：源码与发行包入口及开发检查。
- tests/unit、integration、manual：纯逻辑、模拟网页、真实桌面验收。

F9 开始时记录 X11 目标。在已授权网页中，扩展通过标签 ID 和文档 ID 绑定编辑器，原文、网址和选区仅保留在目标文档的扩展隔离环境中。原输入框校验通过后直接编辑，不激活标签，不经过系统剪贴板。无法绑定的输入使用 X11 焦点保护。听写进行中 F8 取消；桌面自动插入失败时保留一个待插入结果，重新点击目标输入框后 F8 重试。重试成功只清除待插入标记，最近转写仍保留；开始下一次听写会覆盖旧的待插入状态。关闭听写会取消任务、关闭页面和面板，但保留待唤醒 F9。近期转写只在内存；语音通过 ChatGPT 网页传给服务端。

本机产生一次听写的 sessionId，扩展用它关联状态、停止、插入与计时。requestId 只对应一条命令或一次回执。旧会话的结果不能覆盖新录音。上次清稿或取消期间只接收一次新的开始请求，本机可先录完短句，F8 仍能取消。

## 通信

本机按下即录模式下，F9 启动 pw-record 和临时 Audio/Source 节点，扩展只在本次绑定的网页文档内为一次音频请求指定设备，沿用 Chrome 的权限检查。收到同名设备就绪确认后按序送入 PCM。再次 F9 停止采集，音频队列排空后才发送结束命令。原始音频不通过 Native Messaging。等待接入最长约 95 秒，取消、断连或出错会清空内存并释放音频进程。

Chrome 到 bridge 使用 4 字节小端长度前缀 JSON；bridge、daemon、panel 使用 UTF-8 JSON 行。协议沿用既有 desktop-command、状态、插入及菜单消息。进一步版本化与状态机契约测试列入后续路线图。

守护进程通过文件锁保证单实例。Chrome 新连接发来模式信息后才替换旧连接。浮窗管道和音频管道都使用非阻塞写入。菜单只传历史预览，复制时按记录编号在本机取全文。浮窗卡顿时只保留每类最新状态，已经部分写入的消息会先写完。
