# 在 Windows 上调试 Jetson 贾维斯

这套工具整理自开发时用过的现场测试。Windows 扬声器播放固定中文测试句，Jetson 的 USB 麦克风拾音。语音在 Jetson 上处理；测试通过 SSH 读取服务日志，或用 Windows 麦克风录下板上扬声器的声音，与已知提示音做相关性比对。日常使用贾维斯可以关闭这些工具。

## 先连通 SSH

Windows 需要 OpenSSH 客户端和 Python 3.10 或更高版本。在下方命令中把 `jetson@板子的地址` 换成自己的 SSH 别名或用户名和地址，首次连接时核对设备的主机指纹。调试脚本使用非交互 SSH，请给自己的 Windows 公钥配置登录权限，或者使用已加载密钥的 SSH Agent。

```powershell
$target = 'jetson@板子的地址'
ssh $target
# 确认进入 Jetson 后，运行 exit 回到 PowerShell
ssh -o BatchMode=yes $target whoami
```

如果使用单独的私钥，SSH 命令可加 `-i "C:\路径\私钥文件"`，下方 Python 命令可加 `--identity "C:\路径\私钥文件"`。路径只留在自己的电脑上。运行测试时将 Windows 电脑和 Jetson 放在彼此能听到的位置。

## 安装并检查

从项目根目录运行。单独的 `status` 只依赖 Python 和 SSH；声学测试还需要 NumPy 和 sounddevice。

```powershell
cd windows-debug
py -3 -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install -r requirements.txt
& $python field_test.py status --target $target
& $python field_test.py devices
```

`devices` 显示 **Windows** 的声卡编号。可选 `--input-device 15`（笔记本麦克风）和 `--output-device 13`（笔记本扬声器）；这些数字只是原测试机上的例子。省略时使用 Windows 默认设备。选择支持 48 kHz 的音频设备。

用 Windows 自带的中文语音生成统一的测试句。在 Windows“设置 → 时间和语言 → 语音”中添加可供桌面程序使用的中文语音，再运行：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\make-fixtures.ps1
```

本次 PowerShell 进程的执行策略仅用于运行当前脚本。生成的 WAV 放在 `fixtures/` 下。测试录音在内存中分析，仓库不收录现场录音。

## 选择测试

在安静时运行，一个测试结束后再开始下一个。除 `status` 和 `devices` 外，这些场景会短暂启停语音助手并发声。若启动测试时贾维斯正在运行，脚本会结束当前对话，测试完再恢复原有运行状态。

| 命令中的场景 | 验证什么 | 云服务使用 |
| --- | --- | --- |
| `status` | 显示语音、按键、网页桥接服务状态，以及 Jetson 的音频设备 | 无 |
| `devices` | 列出 Windows 麦克风和扬声器 | 无 |
| `startup` | 冷启动，实录比对开场播报、加载提示音、就绪播报的顺序 | 使用本地提示音 |
| `shutdown` | 关闭服务，实录比对“贾维斯已下线”，确认最终状态为 inactive | 使用本地提示音 |
| `wake-stop` | 普通谈话、单独唤醒后等待超时、再次唤醒并说“先这样”、再说无关内容；检查日志中是否出现云调用 | 临时测试进程拦截识别、对话和合成。只要尝试请求云端就判为失败，不产生该测试的 API 费用 |
| `echo` | 复现早期的一句话复读测试。Windows 播放测试句，Jetson 识别并合成，再用 Windows 麦克风比对实际播出的声音与合成结果 | 会调用百炼 ASR 和 TTS |
| `conversation` | 说出带唤醒词的问题，在第一轮回答播完约 12 秒后直接追问，检查两轮都经历识别、回答播放和续聊，最后本地退出。可听第二轮是否记住第一轮的数字 | 会进行两轮真实问答 |
| `interrupt` | 请求一段较长的回答，在回答播放中说“先这样”，验证结束后普通谈话不触发新一轮 | 会进行一轮真实问答 |

```powershell
& $python field_test.py startup --target $target
& $python field_test.py shutdown --target $target
& $python field_test.py wake-stop --target $target
```

看到 `PASS` 表示该场景的检查通过。声学比对过低时，先确认 Windows 麦克风能录到 Jetson 的声音；出现“等待问题 5 秒”超时，则检查 Jetson 能否听见 Windows 的播放设备。`conversation` 检查服务事件与续聊时序，回答内容可由人耳核对。

## 代码位置

- [field_test.py](field_test.py) 管理 SSH 日志、服务状态和回归场景。
- [audio.py](audio.py) 源自原来的房间录音测试，负责播放、录音以及波形比对。
- [echo.py](echo.py) 保留早期实体麦克风到扬声器的复读验证。
- [make-fixtures.ps1](make-fixtures.ps1) 用 Windows System.Speech 生成可重复的普通话测试语音。
