# Jetson 贾维斯

运行在 JetArm 的 Jetson Orin NX 上的中文语音助手。短按扩展板 KEY1 启动，听到就绪播报后说“贾维斯”。说“先这样”结束本轮对话，短按 KEY2 或点桌面的“关闭贾维斯”会播报“贾维斯已下线”并退出。固定提示音可离线播放。

## 仓库内容

| 目录 | 内容 |
| --- | --- |
| `jetson-voice/` | 离线唤醒、结束口令、连续对话、语音识别与合成、中文数字朗读、启动和关闭播报、GPIO 按键 |
| `jetson-voice/sounds/` | 板上实际使用的男声提示音和状态音 |
| `jetson-voice/models/` | Silero VAD、中文关键词模型、词表和结束口令识别器词表 |
| `web/` | 网页对话桥接的启动、就绪检查、激活脚本和当前设备的源码补丁 |
| `systemd/`、`desktop/` | 用户服务、服务配置和桌面图标 |
| `config/` | 本机代理、语音服务密钥与网页桥接的配置模板 |

## 在另一台 Jetson 恢复

以下步骤面向新的 Ubuntu 22.04 环境，在仓库根目录运行。原设备的语音环境使用 Python 3.10，网页桥接使用 Python 3.11。音频设备为 USB PnP Audio Device，物理按键绑定针对这款 JetArm 扩展板。

### 语音助手

系统需有 PulseAudio 客户端、libgpiod 1.x 工具、Python venv 和能访问 `/dev/gpiochip0` 的桌面用户。以下命令还原模型和语音程序。约 78 MiB 的结束口令识别模型会从固定版本下载；脚本会验证它与原板文件的 SHA-256 一致。

```sh
python3 tools/fetch_model.py
cp -a jetson-voice "$HOME/"
python3.10 -m venv --system-site-packages "$HOME/jetson-voice/.venv"
"$HOME/jetson-voice/.venv/bin/pip" install -r requirements-voice.txt
mkdir -p "$HOME/.config/jetson-voice" "$HOME/.config/systemd/user/jarvis.service.d"
install -m 600 config/env.example "$HOME/.config/jetson-voice/env"
install -m 600 config/jetson-clash.env.example "$HOME/.config/jetson-voice/jetson-clash.env"
cp systemd/jarvis.service systemd/jarvis-buttons.service "$HOME/.config/systemd/user/"
cp systemd/jarvis.service.d/*.conf "$HOME/.config/systemd/user/jarvis.service.d/"
```

在本机的 `~/.config/jetson-voice/env` 填入自己的 DashScope API 密钥。代理模板使用 Jetson 上 Clash 的 HTTP 混合端口 `127.0.0.1:7897`，请按新机器的配置调整。启用和检查服务可用以下命令。

```sh
systemctl --user daemon-reload
systemctl --user enable --now jarvis-buttons.service
systemctl --user start jarvis.service
journalctl --user-unit=jarvis.service -b -f
```

`systemctl --user stop jarvis.service` 会播放关闭语音并停止录音。需要让语音助手也随用户会话启动时，执行 `systemctl --user enable jarvis.service`。原板使用 `jetson` 账号，桌面图标的 Exec 路径是 `/home/jetson/jetson-voice/run.sh`；使用其他账号时先改成对应的绝对路径，再复制图标到桌面并允许启动。

### 网页对话

在已安装 Google Chrome 和 Python 3.11 的 Jetson 桌面环境中还原桥接。下面的提交和补丁共同对应板上的实际源码，包含连续追问沿用网页会话和读取页面回复的适配。[桥接上游](https://github.com/Octo-Lex/ChatGPT-Web2API)

```sh
web="$HOME/.local/share/jarvis-web"
mkdir -p "$web"
git clone https://github.com/Octo-Lex/ChatGPT-Web2API.git "$web/app"
git -C "$web/app" checkout --detach 497527dceabfa3f95961e23c291e618c5570f1ac
git -C "$web/app" apply --check "$PWD/web/jetson.patch"
git -C "$web/app" apply "$PWD/web/jetson.patch"
python3.11 -m venv "$web/venv"
"$web/venv/bin/pip" install "$web/app"
cp web/activate.py web/wait-browser.py web/open-chat-browser.sh "$web/"
cp systemd/jarvis-web*.service "$HOME/.config/systemd/user/"
```

为新安装生成本机桥接密钥。以下命令会保留已有配置。

```sh
python3 - <<'PY'
import json, os, secrets
from pathlib import Path
home = Path.home()
target = home / '.config/jetson-voice/web-bridge.json'
if not target.exists():
    config = json.loads(Path('config/web-bridge.json.example').read_text())
    config['api_keys'] = [secrets.token_urlsafe(32)]
    config['user_data_dir'] = str(home / '.local/share/jarvis-web/chrome-profile')
    with os.fdopen(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as out:
        json.dump(config, out)
PY
systemctl --user daemon-reload
systemctl --user enable --now jarvis-web-browser.service jarvis-web-bridge.service
```

在弹出的 Chrome 窗口登录自己的 ChatGPT 账号，再运行 `systemctl --user enable --now jarvis-web-activate.service`。激活服务会用两道连续的算术题验证网页对话，成功后才切换后端。语音识别和动态语音合成继续使用 DashScope。仓库中的配置均为模板，真实密钥、Clash 订阅、浏览器个人资料和会话记录保存在各自设备上。

## 模型与第三方代码

[Silero VAD](https://github.com/snakers4/silero-vad) 的许可随模型保存在 `jetson-voice/models/Silero-LICENSE.txt`。中文关键词检测使用 [sherpa-onnx 的 Wenetspeech Zipformer 模型](https://huggingface.co/csukuangfj/sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01)。本地结束口令复核使用 [中文小型 Paraformer](https://huggingface.co/csukuangfj/sherpa-onnx-paraformer-zh-small-2024-03-09)。网页桥接上游的 MIT 许可位于 `web/UPSTREAM-LICENSE`。
