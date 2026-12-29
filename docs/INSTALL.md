# 安装、更新与卸载

## 环境

目标是 Ubuntu X11、Google Chrome、Python 3.10+ 和已登录可用的 ChatGPT 网页。用 `echo "$XDG_SESSION_TYPE"` 确认 X11；Wayland 暂不支持。请在自己的桌面终端操作，不使用 sudo 运行安装器。

```bash
sudo apt install python3-venv python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1 gir1.2-atspi-2.0 at-spi2-core xclip libpulse0 pipewire-bin fonts-noto-cjk
```

提示音可选安装 `libcanberra-gtk3-bin`。安装器准备自己的虚拟环境，需要 pip 可以安装 python-xlib；pulsectl 是音量和停顿检测的可选依赖。

## 从源码或发布包安装

在仓库或解压包根目录检查环境。先处理所有 FAIL 项，OPTIONAL 项只影响相应功能。

```bash
python3 scripts/dictate.py doctor
python3 scripts/dictate.py install
```

1. 打开 `chrome://extensions`，启用开发者模式，点击“加载已解压的扩展程序”。按 Ctrl+L，粘贴安装器打印的扩展目录，选中该文件夹。
2. 运行 `dictate status`，确认 `running` 和 `connected` 都是 `true`。如果命令未加入 PATH，用安装器打印的命令完整路径代替 `dictate`。
3. 确认 Chrome 已登录 ChatGPT，手动听写一次授予麦克风权限。点击目标输入框，用 F9 开始和结束听写。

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
| `DICTATION_GTK_PYTHON` | 能导入 GTK 和 AT-SPI 的 Python，默认从系统命令目录查找 |

路径请使用绝对路径。安装目录应为空或属于现有的 dictate 安装。Chrome 和桌面的配置目录应与当前登录会话一致。只想改变程序存放位置时，可以这样安装。

```bash
DICTATION_INSTALL_ROOT="$HOME/应用/听写" \
DICTATION_BIN_DIR="$HOME/bin" \
python3 scripts/dictate.py install

"$HOME/bin/dictate" paths
```

命令、桌面自启动和 Chrome 通信入口会记住安装时的路径。默认通信 socket 和显示器随登录会话变化。自定义安装后请用已安装的命令管理更新与卸载，避免源码命令从另一个终端读到不同的路径。

## 更新与旧版迁移

先结束听写，处理待重试的录音和待插入的文字。更新会重启服务并清空内存历史。

- **从 0.3.0 或更早版本升级**。在 Chrome 停用旧扩展，在新源码或发布包根目录运行 `python3 scripts/dictate.py install`。如原安装自定义了目录，沿用原设置。加载安装器打印的目录。首次迁移会改变 ID，需重新授权常用网站。确认连接正常后可移除旧扩展。
- **从 0.3.1 更新**。在新源码或发布包目录用 `python3 scripts/dictate.py install` 更新一次，沿用原安装路径以启用新启动器，然后重新加载现有扩展。
- **后续更新**。在新源码或解压目录运行 `dictate update --source "$PWD"`。0.5.1 起，已安装的扩展重新连上本机服务后发现磁盘上是新版本，会在没有听写任务时自动重新加载，无需打开 `chrome://extensions`。从 0.5.0 或更早版本更新时，还需在 Chrome 手动重新加载一次扩展。同一安装目录下 ID 和网站授权保持不变。安装器先检查新代码，启动失败会恢复旧程序、扩展和启动配置。共享 Python 环境的依赖变更不在回退范围内。
- **换电脑或移动安装目录**。在新位置重新安装并加载新目录。原机迁移前先卸载旧安装，默认保留设置和缓存。避免直接搬运虚拟环境和 Chrome 通信配置，它们记录了本机的实际路径。

## 关闭和卸载

右键“关闭听写”进入待唤醒状态，保留 F9 监听。要卸载，先在 Chrome 移除扩展，再执行 `dictate uninstall`。卸载会停止服务并删除程序、命令、通信配置和自启动项，默认保留设置与缓存。

## 发布包

在 Git 仓库根目录运行 `python3 scripts/package.py`，生成 `dist/dictate-X.Y.Z.zip` 和对应的 `.zip.sha256`。在下载目录运行 `sha256sum -c dictate-X.Y.Z.zip.sha256` 校验完整性。构建时读取 Git 索引中的源码和文档清单，新增文件须先纳入版本管理。使用解压包安装无需 Git。
