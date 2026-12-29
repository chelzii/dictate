# 安装、更新与卸载

## 环境

安装前，先在 Chrome 登录 ChatGPT，确认网页听写能正常返回文字。dictate 复用这一登录状态，无需配置 API 密钥。

| 项目 | 要求 |
| --- | --- |
| 桌面 | Linux X11，主要在 Ubuntu 验证。Wayland、Windows 和 macOS 尚未适配 |
| 浏览器 | Google Chrome 118+，允许加载已解压的扩展程序 |
| 运行环境 | Python 3.10+、GTK 3、WebKitGTK 4.1。按下即录使用 PipeWire，桌面回填使用 AT-SPI |

以下以 Ubuntu 为例。在桌面终端运行 `echo "$XDG_SESSION_TYPE"`，确认输出为 `x11`。用 apt 安装系统依赖后，返回当前桌面用户运行听写安装器。

```bash
sudo apt install python3-venv python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1 gir1.2-atspi-2.0 at-spi2-core xclip libpulse0 pipewire-bin fonts-noto-cjk
```

0.5.0 起所有浮窗主题都需要 WebKitGTK 4.1，包括经典主题。从更早的版本升级时也请先安装 `gir1.2-webkit2-4.1`。提示音可选安装 `libcanberra-gtk3-bin`。

安装器会创建独立的 Python 虚拟环境，并通过 pip 安装 `python-xlib` 和 `pulsectl`。按下即录需要 `pulsectl`、PipeWire 和 `stdbuf`。如果本机无法采集，网页直接录音时请等录音提示再讲话。

## 从源码或发布包安装

从 [GitHub Releases](https://github.com/chelzii/dictate/releases/latest) 下载同一版本的 ZIP 和 `.zip.sha256`。将两份文件放在同一个新目录，进入该目录后校验并解压。以下命令以 0.5.1 为例。

```bash
sha256sum -c dictate-0.5.1.zip.sha256
unzip dictate-0.5.1.zip
cd dictate
```

也可以运行 `git clone https://github.com/chelzii/dictate.git`，再进入 `dictate` 目录。以下操作从含 `scripts/` 的根目录执行。先处理所有 `FAIL` 项，`OPTIONAL` 项只影响相应功能。

```bash
python3 scripts/dictate.py doctor
python3 scripts/dictate.py install
```

1. 打开 `chrome://extensions`，启用开发者模式，点击“加载已解压的扩展程序”。按 Ctrl+L，粘贴安装器打印的扩展目录，选中该文件夹。
2. 运行 `dictate status`，确认 `running` 和 `connected` 都是 `true`。如果命令未加入 PATH，用安装器打印的命令完整路径代替 `dictate`。
3. 在 ChatGPT 网页手动听写一次，授予麦克风权限并清空测试草稿。在目标输入框按 F9 讲话，再按 F9 停录。
4. 在其他网站需要后台回填时，打开目标页面，点击 Chrome 工具栏的「dictate」→「为此网站开启后台回填」→「允许」。撤销也在同一面板操作。

安装后可以移动或删除源码和解压目录。Chrome 使用安装目录下的独立文件，切换源码分支不会改变运行版本。

## 自定义安装

`dictate paths` 输出当前安装的实际目录、预期扩展 ID、通信配置和解释器位置。安装前可用 `python3 scripts/dictate.py paths` 预览当前终端下的路径。

| 环境变量 | 默认值及作用 |
| --- | --- |
| `DICTATION_INSTALL_ROOT` | 程序专用目录，默认为 `$XDG_DATA_HOME/chatgpt-dictation` |
| `DICTATION_BIN_DIR` | 命令目录，默认 `~/.local/bin` |
| `XDG_DATA_HOME` | 用户数据目录，默认 `~/.local/share` |
| `XDG_CONFIG_HOME` | 设置和桌面自启动的根目录，默认 `~/.config` |
| `CHROME_CONFIG_HOME` | Chrome 通信配置的根目录，默认跟随 `XDG_CONFIG_HOME` |
| `XDG_CACHE_HOME` | 运行状态、日志和浮窗位置的根目录，默认 `~/.cache` |
| `XDG_RUNTIME_DIR` | 由当前登录会话提供，默认用于本机通信 socket |
| `DICTATION_GTK_PYTHON` | 能导入 GTK 3、WebKit2 4.1 和 AT-SPI 的 Python，默认从系统命令目录查找 |

路径请使用绝对路径。安装目录应为空或属于现有的 dictate 安装。Chrome 和桌面的配置目录应与当前登录会话一致。只想改变程序存放位置时，可以这样安装。

```bash
DICTATION_INSTALL_ROOT="$HOME/应用/听写" \
DICTATION_BIN_DIR="$HOME/bin" \
python3 scripts/dictate.py install

"$HOME/bin/dictate" paths
```

命令、桌面自启动和 Chrome 通信入口会记住安装时的路径。默认通信 socket 和显示器随登录会话变化。自定义安装后请用已安装的命令管理更新与卸载，避免源码命令从另一个终端读到不同的路径。

## 更新与旧版迁移

**先处理浮窗中的待办。** 更新会重启本机服务，清空内存中的录音、转写历史和待插入文字。扩展等待空闲后才重载，无法保护服务重启时的内存数据。

运行 `dictate status`，记录升级前的 `extensionVersion`。如果 `connected` 为 `false`，先核对 Chrome 扩展页中的版本。下载并解压新版本后，在新版本根目录按下表操作。

| 正在运行的扩展版本 | 操作 |
| --- | --- |
| 0.5.1 及以后 | 运行 `dictate update --source "$PWD"`。服务重启后，扩展重新连接，发现磁盘版本变化时会等到空闲再重载 |
| 0.3.2 至 0.5.0 | 运行同一条更新命令，然后到 `chrome://extensions` 点一次现有扩展的「重新加载」 |
| 0.3.1 | 沿用原安装路径运行 `python3 scripts/dictate.py install`，启用新启动器，再手动重载一次 |
| 0.3.0 及更早 | 停用旧扩展，沿用原安装设置运行 `python3 scripts/dictate.py install`，加载打印的新目录并重新授权常用网站。确认连通后再移除旧扩展 |

更新后再次运行 `dictate status`，确认 `running`、`connected` 均为 `true`，`extensionVersion` 与新版本一致。若版本未变化，见 [升级排障](TROUBLESHOOTING.md#更新后版本没有变化)。

- **更新由你发起**。扩展只检查本机已经安装的文件，不会从 GitHub 自动下载版本。同版本代码修改后需手动重新加载。
- **保持原安装目录**。同一路径保留扩展 ID 和网站授权。换电脑或移动安装目录时需要重新安装、加载新目录并核对授权。虚拟环境和通信配置内含本机路径，请勿直接搬运。
- **安装失败**。安装器先检查新代码，启动失败时回滚旧程序、扩展和启动配置。共享 Python 环境的依赖变动不在回退范围内。

## 关闭和卸载

右键“关闭听写”进入待唤醒状态，保留 F9 监听。要卸载，先在 Chrome 移除扩展，再执行 `dictate uninstall`。卸载会停止服务并删除程序、命令、通信配置和自启动项，默认保留设置与缓存。

## 发布包

在 Git 仓库根目录运行 `python3 scripts/package.py`，生成 `dist/dictate-X.Y.Z.zip` 和对应的 `.zip.sha256`。在下载目录运行 `sha256sum -c dictate-X.Y.Z.zip.sha256` 校验完整性。构建时读取 Git 索引中的源码和文档清单，新增文件须先纳入版本管理。使用解压包安装无需 Git。
