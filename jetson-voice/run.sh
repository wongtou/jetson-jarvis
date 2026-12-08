#!/bin/sh
set -eu
case "${1:-listen}" in
    start|stop|status) exec systemctl --user "$1" jarvis.service ;;
    desktop-stop)
        systemctl --user stop jarvis.service
        notify-send -a '贾维斯' '贾维斯已关闭' '语音助手已停止监听麦克风。' || :
        ;;
    listen)
        printf '%s\n' '贾维斯语音助手' '双击桌面的「关闭贾维斯」可停止麦克风监听。关闭这个状态窗口只会收起日志。'
        if systemctl --user is-active --quiet jarvis.service; then
            systemctl --user kill --kill-who=main --signal=USR1 jarvis.service
        else
            printf '%s\n' '正在启动，听到就绪播报后即可说话。'
            systemctl --user start jarvis.service
        fi
        exec 9>"${XDG_RUNTIME_DIR:?}/jarvis-status-window.lock"
        flock -n 9 || exit 0
        pid=$(systemctl --user show -p MainPID --value jarvis.service)
        [ "$pid" -gt 0 ] || exit 0
        invocation=$(systemctl --user show -p InvocationID --value jarvis.service)
        journalctl "_SYSTEMD_INVOCATION_ID=$invocation" "_UID=$(id -u)" -n 12 -f -o cat 9>&- &
        log_pid=$!
        trap 'kill "$log_pid" 2>/dev/null || :' EXIT
        trap 'exit 0' HUP INT TERM
        tail --pid="$pid" -s 0.4 -f /dev/null 9>&-
        ;;
    *) printf '%s\n' '用法：run.sh [start|stop|status]，不加参数时打开状态窗口。'; exit 2 ;;
esac
