# 本机与扩展通信

Chrome 扩展使用 Native Messaging 主机 `com.chelizi.chatgpt_dictation`。名称是已安装扩展与系统注册文件的约定，版本检查会比对两端。Linux 只为当前安装目录对应的扩展 ID 注册该主机。

Chrome 消息以 4 字节本机字节序的无符号长度开头，后接 UTF-8 JSON。本机桥接进程按完整帧读取，输入上限为 1 MiB。Linux 服务与桥接器使用 Unix socket，按换行分隔 JSON。音频通过本次录音的临时麦克风传送，不通过消息传输。

## 重连与重载

扩展通过 `mode.version` 报告正在运行的版本。服务接受连接并返回 `hello` 后，0.5.1 起的扩展调用 `reloadIfUpdated()`，禁用缓存读取扩展目录中的 `manifest.json`，与 `chrome.runtime.getManifest().version` 比较。

- 磁盘版本一致或读取失败时跳过重载。仅修改同版本代码时需手动重载。
- 版本不同且队列仍有任务、任一路仍忙或主会话还存在时，每 2 秒复查一次是否空闲。空闲后调用 `chrome.runtime.reload()`，重连时重新报告版本。
- 该机制只负责加载已经安装的扩展文件。安装器更新本机服务会清空进程内存，操作前仍须处理待办。

## 一段听写

| 消息 | 方向 | 约定 |
| --- | --- | --- |
| `mode`、`hello` | 扩展与服务握手 | 能力包括 `bufferedMic` 和 `parallel`。未完成握手的连接不能替换已有连接 |
| `desktop-command` | 服务到扩展 | `action` 表示启动、停止、取消或重连等操作，`sessionId` 关联整段，`requestId` 关联一次命令 |
| `scheduled`、`status`、`progress` | 扩展到服务 | 传递排队、网页录音就绪、转写、网络等待和最终状态。只有匹配当前设备的录音确认才能启动音频传送 |
| `insert`、`insert-result` | 扩展请求，服务应答 | 用任务编号查找原绑定。网页目标由扩展核验，桌面目标由本机核验。同一段只能交付一次 |
| `retain`、`history` | 扩展到服务 | 保留待插入结果或候选文字。候选文字仅供用户查看和复制 |

`target.nativeEditor` 表示已启动桌面控件绑定，`target.editorKey` 是平台提供的排序标识。扩展无需读取窗口结构，也不能据此证明控件仍存在。未获授权的网页无法自动回填。延迟连接时 `lateBind` 防止把后切换到的网页当作原目标。

每路会话独立持有取消信号、文档引用和草稿清理状态。提交前才允许自动重接音频，提交后只在已绑定的原文档检查结果和明确的听写重试按钮。详细的超时与恢复策略见 [架构说明](ARCHITECTURE.md)。
