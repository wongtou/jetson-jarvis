# Jetson 贾维斯

**把一块闲置的机械臂主控板，变成工作台上的中文 AI 助手。**

这个项目从一块 JetArm 机械臂里的 Jetson Orin NX 开始。给它接上 USB 麦克风和扬声器，按下启动键，就能像《钢铁侠》里那样喊一声“贾维斯”。哪怕双手正忙着装小车，也能开口问它。

**想直接上手？** 说“奥特曼说明书”，或查看[简短使用说明书](jetson-voice/guide/使用说明书.md)、[听男声录音](jetson-voice/guide/使用说明书.wav)。

> **你**　贾维斯，一辆小车有四个轮子，每个轮子用两颗螺丝，要准备几颗？
>
> **贾维斯**　八颗。
>
> **你**　那做三辆呢？
>
> **贾维斯**　二十四颗。

待命时，Jetson 在本地听唤醒词。叫到它以后，它才把问题交给云端识别和回答。每次回答播完，你有 15 秒可以像上面这样直接追问。说一句“先这样”，它就回到待命。只要 Jetson 自己能联网，工作台上的 Windows 电脑就可以关掉。

平常提问时，贾维斯先用一两句话回答。如果答案很长，它会在一段之后提示还有内容。说“继续”可以从停下的位置往下听，说“全部讲完”可以听到结尾。也可以一开始就说“请详细讲讲月相为什么会变化”，让它连贯地讲完。朗读途中想结束，直接说“先这样”或“停一下”，也可以短按左键 **T1（KEY1）**。当前声音和后面排队的段落都会停止，下一次提问时再叫“贾维斯”。“先这样”是留给人说的结束口令。模型提示词要求用“结束口令”代称，播放前也会检查完整回答，避免助手念出口令打断自己。

同样是问操作方法，说“把步骤完整讲一遍”，它会一次讲完；说“带着我做，我做完一步再告诉你”，它每次只给下一步。想调整它的口吻、回答长短或澄清问题的习惯，可以修改 [jarvis_dialogue.py](jetson-voice/jarvis_dialogue.py) 开头的 `SYSTEM`。在已部署的 Jetson 上，这个文件位于 `~/jetson-voice/jarvis_dialogue.py`，修改后重启 `jarvis.service` 即可生效。

### 说“奥特曼”打开语音设置

单独叫“奥特曼”会听到“设置已打开”，接着说想查什么或改什么。连着说“奥特曼说明书”会直接播放说明书。Jetson 用离线中文识别听取口令。下表中的额度、余额和故障查询可以直接在本地识别意图。其他表述会交给已授权的 ChatGPT 套餐模型分类。Jetson 校验动作和参数，用本地录音播报结果。说“先这样”可以离开，20 秒没有新指令也会回到待命。

| 可以这样说 | 结果 |
| --- | --- |
| “现在音量是多少？”“调大一点”“音量调小十个百分点” | 查询 USB 扬声器的实际音量，每档加减 10 个百分点。 |
| “把音量调到百分之四十二” | 设置绝对音量，允许 0–100%。音量为零时仍可说“奥特曼”，稍停后说“音量调大一点”。 |
| “当前是什么模型？”“切到大模型” | 大、中、小分别对应 `gpt-6.2-astra`、`gpt-6.2-sol`、`gpt-6-luna`。下一次普通对话使用所选模型。 |
| “把思考调低”“用中等思考”“切换到高思考” | 分别发送 `low`、`medium`、`high`。说“恢复默认思考”可交回接口决定。 |
| “切到小模型，立即回答” | 一次保存小模型和 `none`。大、中模型要求至少低思考，不兼容的组合会得到语音提示。 |
| “查一下 ChatGPT 额度”“五小时额度什么时候重置？” | 按需读取 Codex 账号的五小时和每周窗口，播报剩余百分比和北京时间。接口缺少某个窗口或重置时间时会说明。 |
| “查阿里云余额”“阿里云账户还剩多少钱？” | 查询账户的可用现金余额。通过本地录音读出金额和币种。 |
| “刚才为什么没回答？” | 离线读出最近一次普通对话的结果，能区分等待问题超时、识别、对话、合成和播放环节。设置查询和续聊窗口自然结束会保留上一条结果。 |

音量持久化在 `~/.config/jetson-voice/speaker-volume`。同目录的 `chatgpt-plan.model` 第一行是模型标识，第二行可选，例如 `reasoning=low`。原来只有一行的配置继续使用服务端默认强度。管理员分类固定使用套餐内的中模型和低思考，独立于普通对话的选择。设置口令是功能入口，听得到设备并能对它说话的人都可以使用。[管理员提示词与动作](jetson-voice/voice_admin.py) · [设置文件](jetson-voice/voice_settings.py)

[在自己的 Jetson 上搭建贾维斯 →](#在新-jetson-上安装)

#### 给额度和余额查询授权

两项查询可以独立启用。运行贾维斯的 Linux 用户需要能找到对应的 CLI，支持安装到 `~/.local/bin/`。故障查询开箱即可用，只在 `~/.config/jetson-voice/last-turn.status` 保存本轮阶段和结果。麦克风完全没有捕捉到的唤醒不会产生新记录。

**ChatGPT 额度**　安装官方 Codex CLI，然后用贾维斯普通对话所用的同一个 ChatGPT 账号授权。这个独立登录用于读取 Codex 账户限额。查询运行 `account/rateLimits/read`，不发送对话，也不消耗一次模型回答。贾维斯单独获准使用的额度以 ChatGPT 用量页面为准。[Codex CLI](https://github.com/openai/codex) · [账户限额接口](https://developers.openai.com/codex/app-server/)

```bash
export CODEX_HOME="$HOME/.config/jetson-voice/codex-quota"
export PATH="$HOME/.local/bin:$PATH"
install -d -m 700 "$CODEX_HOME"
codex -c 'cli_auth_credentials_store="file"' login --device-auth
```

**阿里云现金余额**　安装支持 OAuth 浏览器登录的官方 Linux ARM64 CLI。在 Jetson 桌面的终端执行下面第一行，用有账单查询权限的身份登录；中国站回车即可，地域填 `cn-qingdao`。第二行可手动核对余额。贾维斯按需读取 `AvailableCashAmount` 和 `Currency`，不保存金额。临时凭据由 CLI 自动续期，授权失效时重新登录即可。[官方安装包](https://github.com/aliyun/aliyun-cli#install) · [浏览器授权](https://help.aliyun.com/zh/cli/oauth-credentials) · [余额查询权限](https://help.aliyun.com/zh/user-center/developer-reference/api-calling-authorization)

```bash
export PATH="$HOME/.local/bin:$PATH"
aliyun configure --mode OAuth --profile jarvis-billing
aliyun bssopenapi QueryAccountBalance --region cn-qingdao --profile jarvis-billing
```

仅需查询余额时，可以给专用 RAM 身份授予 `bss:DescribeAcccount`。首次使用 OAuth 的账号可能需要管理员启用官方 CLI 应用并分配使用身份。人在 Windows 时，可以在自己的 SSH 终端给登录命令加 `--no-browser`，按照提示在浏览器授权，将回调地址粘回自己的终端。

### 用声音管理提醒、记忆和笔记

叫一声 **“奥特曼”**，听到“设置已打开”就可以说下面的命令，也可以把唤醒词和命令连成一句。

| 想做什么 | 可以这样说 | 会发生什么 |
| --- | --- | --- |
| 查网络 | “查一下网络状态” | 播报当前 Wi-Fi 名称、无线网卡的 IP 和互联网实测结果。没有连 Wi-Fi 时会报告当前默认线路的地址。 |
| 倒计时 | “半个小时之后提醒我关烤箱” | 先读回时长和事项。说“确认”后开始计时，也可以说“取消”。 |
| 指定日期和时间 | “明天下午三点半提醒我开会”“十二月二十五号上午九点提醒我打电话” | 按 Jetson 的本地时间保存一次性提醒。只说几点时取下次该时刻，先听读回的日期和二十四小时制时间，再确认。 |
| 检查或取消 | “查看提醒”“取消下一个提醒”“取消刚设的闹钟” | 可连续设置多个倒计时和日期提醒，每条单独确认。查询时会按时间读出全部待办；同一时刻到期的提醒会依次响起。取消前会读出具体事项，请再确认。 |
| 跨唤醒记住聊天 | “打开长记忆”“关闭长记忆” | 打开后再叫“贾维斯”，例如告诉它“接下来你是我的英语老师”。停顿、说“先这样”或进入设置，都保留普通对话的历史。关闭开关或重启贾维斯会清空这段内存。 |
| 连续口述笔记 | “开始口述笔记” → “确认开始” | 也可以说“取消”。确认并听到开始提示后再讲，中间可以停顿。板上分段识别中文、写入文字并保留时间。结束时停顿一下，单独说 **“星河归档”**。 |
| 连续查笔记 | “查询记事本” | 随后可以直接提问。首次提问时把当时全部文字笔记作为资料交给已授权的 ChatGPT，后面可以连续追问，没有十五秒超时。说 **“先这样”** 同时退出问答和设置。再次进入会读取最新笔记。 |
| 离线录音 | “开始录音” → “确认开始” | 听到开始提示后录制带时间的 WAV。停顿时继续录音；单独说 **“星河归档”** 保存。同一次录音超过三十分钟会自动接着写下一份 WAV。 |
| 将录音转成笔记 | “录音解析” | 用板上的中文模型逐段转写尚未解析的录音，按原录制时间进入同一个记事本。保留原音频；再次运行会接着处理未完成部分。断网也能转写。 |

提醒服务独立于语音助手。到点后先停止普通问答或朗读，再响铃一声，将同一条提醒读两遍，两遍之间稍作停顿。正在记录的笔记和录音会暂停收音，提醒播完自动接着录，提醒内容不会混进记录。笔记问答可以在提醒后继续提问。关闭语音助手仍然可以响铃；整机关机期间到期的提醒会在下次开机、用户服务和音箱可用后补播。若设备在响铃时掉电，该提醒可能补播一次。

数据默认位于 `~/.local/share/jetson-jarvis/`。私有数据库 `organizer.sqlite3` 保存提醒、笔记文字和录制时间，每次记录对应一个以日期和时间开头的子目录。长记忆只存在贾维斯进程的内存里，笔记问答使用独立上下文。笔记或历史超过单次模型上下文预算时，程序按块读取全部材料，再依据当前问题汇总；这种提取可能遗漏细节。只有主动进入笔记问答并提问时，笔记才会发送给 ChatGPT。录音、转写和提醒播报平时无需云端；提醒和设置使用板上的普通话神经网络男声。模型未安装或无法合成时会启用 eSpeak NG 备用播报。说明书使用预先录制的聊天男声，断网也能播放。[离线提醒男声模型](https://huggingface.co/csukuangfj/vits-zh-hf-fanchen-wnj)

## 已装好的设备：改密钥、登录、启停

| 想做什么 | 在哪里操作 |
| --- | --- |
| 更换语音 API 密钥 | 在 Jetson 上运行 `vi ~/.config/jetson-voice/env`，修改 `DASHSCOPE_API_KEY`。当前设备的完整路径是 `/home/jetson/.config/jetson-voice/env`。保存后运行 `systemctl --user restart jarvis.service`。 |
| 授权 ChatGPT 套餐 | 按下文“使用官方 ChatGPT 套餐回答”在浏览器授权。在 ChatGPT 的“设置 → 用量”中管理贾维斯的额度。 |
| 登录可选的网页后端 | 若使用旧版网页桥接，在 Jetson 桌面的贾维斯专用 Chrome 窗口登录。 |
| 开始使用 | 短按扩展板 **KEY1**，或双击桌面的“贾维斯语音助手”。若开机后已经待命，再按 KEY1 会重播就绪提示。听到提示后说“贾维斯”。 |
| 结束对话或关闭程序 | 说“先这样”会结束对话，下一次需要重新唤醒。短按 **KEY2** 或双击“关闭贾维斯”会停止监听，播完“贾维斯已下线”后退出。 |
| 关闭整台 Jetson | 持续按住右侧 **T2（KEY2）** 满 **3 秒**，听到“Jetson 即将关机”就可以松手。播完后板子会正常关机。 |
| 改 Jetson 本机代理 | 编辑 `~/.config/jetson-voice/jetson-clash.env`，保持端口与 Jetson 自己的 Clash 一致；重启正在使用的语音、浏览器和桥接服务。 |

`env` 里的密钥来自**阿里云百炼北京地域**，供实时语音识别、动态语音合成以及可选的通义对话后端使用。ChatGPT 网页后端使用浏览器登录。`web-bridge.json` 的 `api_keys` 是随机生成的**本机桥接密钥**，由同一台板上的两个进程共用。[百炼 API Key 获取说明](https://help.aliyun.com/zh/model-studio/get-api-key)

## 从语音复读到可连续对话的助手

| 开发阶段 | 设计和实际行为 | 代码 |
| --- | --- | --- |
| 打通麦克风和扬声器 | Jetson 以 16 kHz 单声道录音，Silero VAD 处理人声片段。早期的语音复读测试依次验证了麦克风、百炼识别、合成和 USB 扬声器。音频设备根据 PulseAudio 名称选择。 | [voice.py](jetson-voice/voice.py) · [usb_audio.py](jetson-voice/usb_audio.py) |
| 加入离线唤醒和本地结束口令 | 待命时在板上检测人声和“贾维斯”，普通谈话留在本机。只说唤醒词会响一声，再等 5 秒；唤醒词和问题也可以一句说完。对话期间持续检测离线结束词“先这样”。朗读时用 PulseAudio 消除扬声器回声，关键词命中就停止当前音频和排队段落；本地中文 Paraformer 并行复核短句。如果本地漏检但云识别返回结束口令，会在发送给对话模型前结束本轮。 | [jarvis.py](jetson-voice/jarvis.py) · [关键词表](jetson-voice/models/kws/keywords.txt) |
| 让等待和追问更自然 | 听到问题后先播放本地应答音。语音识别或合成较慢时响一声短提示音，对话模型等待约 10 秒时才播报“等待结果”。回答播完开始计算 15 秒续聊窗口，窗口内开口可以把话说完。超时或主动结束会清空本轮本地历史。 | [对话循环](jetson-voice/jarvis.py) |
| 控制长答和中途恢复 | 普通问题首次最多播 100 个字符，优先在句末停顿。“继续”每次最多再播 180 个字符，使用内存中的余文。明确要求详述时分段读完。每段最多 64 个原文字符，同次播报复用语音连接，播放上一段时准备下一段。合成遇到断网会重试当前段一次。合成仍报网络或服务错误时，可在本地提示后 15 秒内要求续播。播放完成的段落才计入本地对话历史。 | [分段和播放进度](jetson-voice/spoken_reply.py) · [播报流程](jetson-voice/jarvis.py) |
| 选择对话后端 | 基础安装使用百炼 `qwen-flash`。启用网页桥接后，在同一轮里沿用网页会话 ID，以便直接在原对话框追问。系统提示要求简短、适合朗读的中文回答。网页处理的是识别后的文字，音频仍由百炼处理。 | [jarvis_dialogue.py](jetson-voice/jarvis_dialogue.py) · [网页适配补丁](web/jetson.patch) |
| 做好声音和故障反馈 | 动态回答用百炼 `qwen-audio-3.1-tts-flash` 的“龙硕”男声。每段都指定平稳语速、轻重音和收住句尾，数字先转成中文再朗读。常用提示预先合成并保存在本地，断网也能播放。 | [朗读风格](jetson-voice/voice.py) · [数字朗读](jetson-voice/spoken_numbers.py) · [提示音](jetson-voice/sounds) |
| 脱离 Windows 独立运行 | 桌面按钮和板载按键都控制同一个 systemd 用户服务。启动时先播报并加载模型，收到麦克风音频后才报告就绪。KEY1 启动、KEY2 关闭，按键监听可随用户会话启动。 | [启动与关闭播报](jetson-voice/jarvis_startup.py) · [实体按键](jetson-voice/jarvis_buttons.py) · [用户服务](systemd) |

听到“想接着听，就说继续”时，余下的文字已经在 Jetson 的内存里。在续聊窗口内说“继续”或“全部讲完”，板上的离线语音模型会先识别口令。命中后直接把余文送去语音合成。若本地没认出，云端语音识别还有一次匹配机会。“继续开着灯会耗多少电”这样有新内容的问题仍会交给对话模型。

## 在新 Jetson 上安装

以下命令从一台已有 **Jetson Linux 桌面**的新设备开始，在普通桌面用户的终端执行。原板实测为 Jetson Orin NX、Jetson Linux R36.3、Ubuntu 22.04.4 ARM64、Python 3.10，使用 USB PnP 麦克风和扬声器。按钮来自 JetArm 的窄扩展板。没有这块扩展板也可以从桌面或命令行使用。

### 1. 安装系统包并取得源码

```bash
sudo apt update
sudo apt install git ca-certificates curl python3.10-venv pulseaudio-utils gpiod \
  netcat-openbsd libnotify-bin xdg-user-dirs gnome-terminal nano espeak-ng iw iproute2
git clone https://github.com/wongtou/jetson-jarvis.git
cd jetson-jarvis
```

公开仓库可以直接克隆，也可以下载 ZIP 后解压。后面的安装命令均从仓库根目录运行。

```bash
pactl list short sources
pactl list short sinks
```

两份列表中都应有名称含 `USB_PnP_Audio_Device` 的 USB 设备。程序只选匹配的真实输入和输出。换用其他声卡时，可按照两份列表修改 [usb_audio.py](jetson-voice/usb_audio.py) 里的 `pulse_device()`。

### 2. 安装模型、Python 环境和服务文件

```bash
python3 tools/fetch_model.py
mkdir -p "$HOME/jetson-voice" "$HOME/.config/systemd/user/jarvis.service.d"
cp -a jetson-voice/. "$HOME/jetson-voice/"
python3.10 -m venv --system-site-packages "$HOME/jetson-voice/.venv"
"$HOME/jetson-voice/.venv/bin/python" -m pip install -r requirements-voice.txt
cp systemd/jarvis.service systemd/jarvis-buttons.service systemd/jarvis-reminders.service "$HOME/.config/systemd/user/"
cp systemd/jarvis.service.d/*.conf "$HOME/.config/systemd/user/jarvis.service.d/"
```

[语音依赖](requirements-voice.txt) 固定了 NumPy、ONNX Runtime、sherpa-onnx、sherpa-onnx-core 和 websocket-client 的版本。[模型脚本](tools/fetch_model.py) 下载中文结束口令模型和普通话男声音色，并逐个核对 SHA-256；唤醒模型、VAD 和提示音随仓库提供。

### 3. 填入自己的 API 密钥，选择联网方式

```bash
cfg="$HOME/.config/jetson-voice"
install -d -m 700 "$cfg"
test -e "$cfg/env" || install -m 600 config/env.example "$cfg/env"
test -e "$cfg/jetson-clash.env" || install -m 600 config/jetson-clash.env.example "$cfg/jetson-clash.env"
nano "$cfg/env"
```

将文件中的一行改为下面的格式，用自己的密钥替换引号内的文字。nano 中按 **Ctrl+O、回车、Ctrl+X** 保存并退出。

```sh
export DASHSCOPE_API_KEY='在这里填入自己的百炼密钥'
```

- **直接访问百炼**：在 `~/.config/jetson-voice/jetson-clash.env` 中将 `http_proxy=`、`https_proxy=` 的值留空，保留 `no_proxy`；服务会读取这个文件。
- **使用原板的无桌面代理**：Mihomo 作为独立的 systemd 用户服务运行。贾维斯沿用 `http://127.0.0.1:7897`。开启 lingering 后，Linux 开机会启动用户服务，SSH、语音及模型请求均可在没有图形会话时使用代理。[Mihomo 服务文档](https://wiki.metacubex.one/en/startup/service/)

在新设备上，先将 ARM64 Mihomo 程序安装到 `~/.local/bin/mihomo` 并设为可执行。装过 Clash Verge Rev 的设备也可以从 `/usr/bin/verge-mihomo` 复制现有内核。创建权限为 `700` 的目录 `~/.config/mihomo/`，将自己的完整 Clash YAML 保存为该目录中权限为 `600` 的 `config.yaml`，按配置需要放入地理数据库或本地规则。将 `mixed-port` 设置为贾维斯使用的端口，并确认端口已释放。

```bash
install -d "$HOME/.config/systemd/user" "$HOME/jetson-voice"
install -m 644 jetson-voice/wait-proxy-clock.sh jetson-voice/update_mihomo.py "$HOME/jetson-voice/"
install -m 644 systemd/mihomo.service systemd/mihomo-update.{timer,service} "$HOME/.config/systemd/user/"
sudo loginctl enable-linger "$USER"
systemctl --user daemon-reload
systemctl --user enable --now mihomo.service
```

原板的完整 YAML 订阅每天自动刷新。要启用同样的更新方式，在权限为 `600` 的 `~/.config/mihomo/subscription.url` 中填入 HTTPS 订阅地址，在 `config.yaml` 中将 `external-controller-unix` 设为该目录下 `control.sock` 的绝对路径。更新器依赖系统 Python 的 `python3-yaml` 包。它保留本机端口和监听设置，通过内核校验后热加载新的节点、策略组和规则。更新失败会在半小时后重试。

```bash
systemctl --user restart mihomo.service
systemctl --user start mihomo-update.service
systemctl --user enable --now mihomo-update.timer
```

配置本机代理后，贾维斯会在就绪播报前检查代理端口，最多等待 25 秒。端口仍未打开时会播报语音识别网络异常，保留离线唤醒。代理恢复后可以直接再次提问。

### 4. 启动、停止和首次验收

```bash
systemctl --user daemon-reload
systemctl --user enable --now jarvis-reminders.service
systemctl --user start jarvis.service
systemctl --user status jarvis.service --no-pager
```

听到就绪提示后，说“贾维斯，二加二等于几”。听完回答直接说“再加一呢”，最后说“先这样”。要确认程序退出，运行下面两行，预期听到关闭提示并看到 `inactive`。

```bash
systemctl --user stop jarvis.service
systemctl --user is-active jarvis.service
```

想随用户会话自动启动助手时运行 `systemctl --user enable jarvis.service`。已有自动启动设置时，可用 `systemctl --user disable jarvis.service` 取消它，再只启用下面的按键服务。

**实体按键**：在这款 JetArm 扩展板上，KEY1 是物理针脚 22（PY.01），KEY2 是针脚 7（PAC.06）。系统使用 libgpiod 1.x 的 `gpiofind` 和 `gpiomon`。NVIDIA 系统的 `jetson-gpio-common` 包提供权限规则。若当前账号无权访问 `/dev/gpiochip0`，安装该包、执行 `sudo usermod -aG gpio "$USER"` 并注销后重新登录。随后执行：

```bash
gpiofind PY.01
gpiofind PAC.06
systemctl --user enable --now jarvis-buttons.service
```

右键在松手时判断短按。持续按满 3 秒后，按键服务通过 USB 音箱播放本地录音 `sounds/poweroff.wav`，播完再请求关机。关机提示可以离线播放，贾维斯退出后也有效。音箱断开或播放失败时，板子仍会正常关机。按住超过 2 秒、但未满 3 秒就松手，不执行操作。

**桌面图标**：在 Jetson 图形终端执行下面的命令，两个入口都会使用当前账号的家目录。GNOME 若显示“允许启动”，右键图标选择该项。

```bash
desk=$(xdg-user-dir DESKTOP)
mkdir -p "$desk"
for src in desktop/Jetson-Voice*.desktop; do
  dest="$desk/$(basename "$src")"
  sed "s|/home/jetson/jetson-voice|$HOME/jetson-voice|g" "$src" > "$dest"
  chmod +x "$dest"
done
```

## 使用官方 ChatGPT 套餐回答

本地部署的贾维斯可以使用 OpenAI 的 Sign in with ChatGPT。授权后，Jetson 把当前问题和本轮近期对话发到官方 Responses API。短回答提示、15 秒追问和本地结束口令照常使用。语音识别和朗读继续使用百炼。

要调整朗读的情绪、节奏或重音，可以修改 `voice.py` 中的 `TTS_INSTRUCTIONS` 并重启贾维斯。它对实时生成的回答生效。固定提示使用 `sounds/` 中的录音，更换这些提示的语气需要重新合成音频。该语音模型按输入和输出 Token 计费。[百炼实时语音合成](https://help.aliyun.com/zh/model-studio/realtime-tts-user-guide) · [模型计费](https://help.aliyun.com/zh/model-studio/qwen-audio-3-1-tts-flash)

1. 若只消费 Plus 包含的额度，在 ChatGPT 的“设置 → 用量”中关闭“允许应用在套餐额度用完后使用额外点数”。账号没有此选项时，应用无法使用这些点数。额度用尽时贾维斯会报告错误。
2. 在已经配置好语音环境的 Jetson 上执行以下命令。在 Jetson 浏览器打开终端显示的本机链接，选择个人 Plus 账号并同意共享套餐用量。通过 SSH 在 Windows 授权时，在 SSH 连接上转发同一端口，例如 `ssh -L 18455:127.0.0.1:18455 用户@板子地址`。

```bash
repo_dir="$PWD"  # 从仓库根目录开始
cd ~/jetson-voice
set -a
. ~/.config/jetson-voice/jetson-clash.env
set +a
.venv/bin/python plan_auth.py
```

3. 授权后，用下列命令查看该账号可用的模型。用其中一个模型标识写入 `~/.config/jetson-voice/chatgpt-plan.model` 以选用套餐回答。先测试一次真实问答，再关闭旧的专用浏览器和桥接服务。

```bash
.venv/bin/python -c 'import requests; from plan_auth import access_token, RESOURCE; r = requests.get(RESOURCE + "/models", headers={"Authorization": "Bearer " + access_token()}, timeout=15); r.raise_for_status(); print([m["slug"] for m in r.json()["models"] if m.get("visibility") == "list"])'
# 将下面的 MODEL 替换为上一步列出的模型标识
printf '%s\n' MODEL > ~/.config/jetson-voice/chatgpt-plan.model
install -m 644 "$repo_dir/systemd/optional/chatgpt-plan.conf" ~/.config/systemd/user/jarvis.service.d/
systemctl --user daemon-reload
systemctl --user restart jarvis.service
# 实测通过后执行
systemctl --user disable --now jarvis-web-activate.service jarvis-web-bridge.service jarvis-web-browser.service
```

套餐模式优先于网页桥接和百炼对话。授权失效、断网或达限时，当前回合结束，不会切换到按量计费的后端。授权凭据位于 Jetson 的私有目录 `~/.config/jetson-voice/chatgpt-plan/`。重新授权可再次运行 `plan_auth.py`。在 ChatGPT “设置 → 安全和登录”中可以撤销授权。[官方接入指南](https://developers.openai.com/siwc/token-sharing-open-source) · [套餐和点数设置](https://help.openai.com/en/articles/20001542-using-your-chatgpt-plan-in-other-apps-and-sites)

## 可选：使用登录后的 ChatGPT 网页对话

只使用百炼对话时，到上一步就可以使用。要复现原板的网页后端，需有可用的 Jetson 图形桌面、已配置的本机 Clash、Google Chrome ARM64 和 Python 3.11。日常使用保留专用 Chrome 会话，由桥接将文本问题发给网页、取回答案。

### 1. 安装 Chrome 和桥接

```bash
curl -fL https://dl.google.com/linux/direct/google-chrome-stable_current_arm64.deb -o /tmp/jarvis-chrome-arm64.deb
dpkg-deb -f /tmp/jarvis-chrome-arm64.deb Architecture
sudo apt install /tmp/jarvis-chrome-arm64.deb
```

上面的架构输出应是 `arm64`。语音依赖继续用 Python 3.10；网页桥接另建 3.11 环境。下面用 uv 安装独立的 Python 3.11。若机器已有带 venv 的 `python3.11`，也可以直接使用它执行 `-m venv`。[uv 的 Python 安装说明](https://docs.astral.sh/uv/guides/install-python/)

```bash
web="$HOME/.local/share/jarvis-web"
mkdir -p "$web"
git clone https://github.com/Octo-Lex/ChatGPT-Web2API.git "$web/app"
git -C "$web/app" checkout --detach 497527dceabfa3f95961e23c291e618c5570f1ac
git -C "$web/app" apply --check "$PWD/web/jetson.patch"
git -C "$web/app" apply "$PWD/web/jetson.patch"
python3.10 -m venv "$web/uv-tools"
"$web/uv-tools/bin/pip" install uv
"$web/uv-tools/bin/uv" python install 3.11
py311=$("$web/uv-tools/bin/uv" python find --managed-python 3.11)
"$py311" -m venv "$web/venv"
"$web/venv/bin/python" -m pip install "$web/app"
cp web/activate.py web/wait-browser.py web/open-chat-browser.sh "$web/"
cp systemd/jarvis-web*.service "$HOME/.config/systemd/user/"
```

### 2. 生成本机桥接密钥并打开登录窗口

```bash
python3 - <<'PY'
import json, os, secrets
from pathlib import Path
home = Path.home()
dest = home / '.config/jetson-voice/web-bridge.json'
if not dest.exists():
    cfg = json.loads(Path('config/web-bridge.json.example').read_text())
    cfg['api_keys'] = [secrets.token_urlsafe(32)]
    cfg['user_data_dir'] = str(home / '.local/share/jarvis-web/chrome-profile')
    with os.fdopen(os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as out:
        json.dump(cfg, out)
PY
systemctl --user daemon-reload
systemctl --user enable --now jarvis-web-browser.service jarvis-web-bridge.service
```

1. 在 **Jetson 桌面**找到刚打开的 Chrome 窗口。在 `chatgpt.com` 点击“登录”，在网页中完成账号验证。如果从 Windows 操作，用 NoMachine 打开 Jetson 桌面，登录那个窗口。
2. 在该窗口手动发一条消息，确认能看见回复。登录保存在 Jetson 的 `~/.local/share/jarvis-web/chrome-profile/`。GitHub 登录、Windows 浏览器的 ChatGPT 会话与这里各自独立。
3. 回到 Jetson 终端执行下面两行。激活程序会发两道连续的算术题，检查答案及会话 ID；两轮都通过才创建标志文件并启动贾维斯。

```bash
systemctl --user enable --now jarvis-web-activate.service
test -f "$HOME/.config/jetson-voice/web-dialogue.enabled" && echo '已启用网页对话'
```

网页退出登录时，回到同一窗口重新登录即可。若首次激活失败，在网页能正常回答后执行 `systemctl --user restart jarvis-web-activate.service`。要切回百炼对话，先执行 `systemctl --user disable --now jarvis-web-activate.service`，再移除 `~/.config/jetson-voice/web-dialogue.enabled` 并开始新一轮对话。浏览器和桥接仅监听本机地址。

### 开机后免输桌面密钥环密码（可选）

官方 ChatGPT 套餐对话和上述 Mihomo 服务都能脱离图形会话。以下密钥环设置适用于需要 Chrome 的可选网页后端。

默认的 Chrome 配置继续使用系统密钥环。要给贾维斯单独使用免解锁的配置，先停掉 `jarvis-web-bridge.service` 和 `jarvis-web-browser.service`（用 `systemctl --user stop`），将 `~/.config/jetson-voice/web-bridge.json` 的 `user_data_dir` 改成当前用户主目录下 `.local/share/jarvis-web/chrome-unattended` 的**绝对路径**。用 `systemctl --user edit jarvis-web-browser.service` 添加以下两行。

```ini
[Service]
Environment=JARVIS_WEB_UNATTENDED=1
```

执行 `systemctl --user start jarvis-web-browser.service jarvis-web-bridge.service`，在新窗口登录一次 ChatGPT。这个配置使用 Chrome 的基本密码存储，本机能读取配置目录的人更容易取得登录状态，请勿在该窗口保存账号密码。原来的浏览器配置仍可用于恢复。要切回去，停止这两个服务，移除上面的环境设置，把 `user_data_dir` 改回原路径，再启动两个服务。[Chromium 的 Linux 密码存储说明](https://chromium.googlesource.com/chromium/src.git/%2Bshow/c3ab4cdbf99d227e960cf6c425adef4ecfbbf5f9/docs/linux/password_storage.md)

## 排查问题

| 看到或听到的现象 | 检查方法 |
| --- | --- |
| 启动后一直没有就绪播报 | 运行 `journalctl --user-unit=jarvis.service -b -n 60 --no-pager`；检查 USB 声卡、扬声器和模型下载是否完成。 |
| 能唤醒，随后提示额度、权限或网络问题 | 按播报区分识别、对话或合成。先核对百炼密钥的地域及额度，再检查 Jetson 的代理。改密钥后重启语音服务。 |
| 听到网络或服务提示之后怎样接着说 | 如果合成中途失败，听到“想接着听，就说继续”后，说“继续”即可从未播完的段落开始。如果是识别或对话连接失败，听到“可以直接再说一遍”后，在 15 秒内重说问题。 |
| 仅播放唤醒词却出现“调用语音识别” | 房间扬声器回放测试中出现过这个现象。用 Windows 的 `wake-stop` 场景复现，它在临时进程里拦截云调用。比较 `等待问题 5 秒` 和 `调用语音识别` 两类日志，再核对麦克风是否拾到了紧接唤醒词的其他声音。 |
| 网页没弹出，或浏览器里能聊天但助手收不到回复 | 先检查本机代理端口，再执行 `curl --noproxy '*' -fsS http://127.0.0.1:18880/health` 并检查 `journalctl --user-unit=jarvis-web-bridge.service -b -n 40`。健康接口可通之后仍需在专用窗口验证登录。 |
| 实体按键没反应 | 运行 `journalctl --user-unit=jarvis-buttons.service -b -f`，短按对应键，查看是否出现 `KEY1: start` 或 `KEY2: stop`。 |
| 从 Windows 观察日志、复现语音问题 | 进入 [Windows 调试指南](windows-debug/README.md)。包括 SSH 状态检查、启动和关闭提示的房间录音比对、离线结束口令以及多轮对话测试。 |

## 模型与上游项目

[Silero VAD](https://github.com/snakers4/silero-vad) 的许可随模型保存在 [Silero-LICENSE.txt](jetson-voice/models/Silero-LICENSE.txt)。中文关键词模型来自 [sherpa-onnx Wenetspeech Zipformer](https://huggingface.co/csukuangfj/sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01)，结束口令复核使用[中文小型 Paraformer](https://huggingface.co/csukuangfj/sherpa-onnx-paraformer-zh-small-2024-03-09)。网页桥接基于 [ChatGPT-Web2API](https://github.com/Octo-Lex/ChatGPT-Web2API)，使用[上游 MIT 许可](web/UPSTREAM-LICENSE)。
