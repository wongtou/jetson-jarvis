$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$voice = [System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
    $installed = $voice.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -like 'zh*' } | Select-Object -First 1
    if (-not $installed) { throw '请先在 Windows 安装中文语音包，再运行本脚本。' }
    $voice.SelectVoice($installed.VoiceInfo.Name)
    $format = [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(16000, 'Sixteen', 'Mono')
    $folder = Join-Path $PSScriptRoot 'fixtures'
    New-Item -ItemType Directory -Path $folder -Force | Out-Null
    $voice.Rate = 0
    $phrases = [ordered]@{
        ordinary = '蓝色的雨伞放在窗边。'
        wake = '贾维斯。'
        stop = '先这样。'
        remember = '贾维斯，请记住，我的幸运数字是七。'
        'long-answer' = '贾维斯，请从一数到二十，每个数字念一遍。'
        follow = '我的幸运数字是多少？'
    }
    foreach ($item in $phrases.GetEnumerator()) {
        $voice.SetOutputToWaveFile((Join-Path $folder ($item.Key + '.wav')), $format)
        $voice.Speak($item.Value)
        $voice.SetOutputToNull()
    }
    Write-Output "已生成 $($phrases.Count) 个中文测试音频：$folder"
} finally {
    $voice.Dispose()
}
