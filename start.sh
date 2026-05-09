#!/bin/bash

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR" || exit 1

# # 禁用 core dump，防止生成大量 core 文件
# ulimit -c 0

# # 等待 D-Bus socket 可用（Docker 环境中很重要）
# echo "等待 D-Bus socket..."
# for i in {1..30}; do
#     if [ -S /var/run/dbus/system_bus_socket ] || [ -S /run/dbus/system_bus_socket ]; then
#         echo "D-Bus socket 已就绪"
#         break
#     fi
#     echo "等待 D-Bus... ($i/30)"
#     sleep 1
# done

# # 检查蓝牙适配器是否可用
# echo "检查蓝牙适配器..."
# if command -v bluetoothctl &> /dev/null; then
#     bluetoothctl show 2>/dev/null || echo "警告: 蓝牙适配器可能未正确挂载"
# fi

# 先运行蓝牙配网服务。配网成功后，ble_server.py 会自动退出；
# 手机端也可以向 WiFi 配置特征值写入 "exit" 或十六进制 "65786974" 手动退出。
python ble_server.py
ble_status=$?
if [ "$ble_status" -ne 0 ]; then
    echo "ble_server.py 未正常完成配网或收到 exit，停止启动 demo.py (exit code: $ble_status)"
    exit "$ble_status"
fi

# kill -9 $(pidof rtk_hciattach) 2>/dev/null; echo 0 > /sys/class/rfkill/rfkill0/state; echo 0 > /proc/bluetooth/sleep/btwrite; sleep 1; echo 1 > /sys/class/rfkill/rfkill0/state; echo 1 > /proc/bluetooth/sleep/btwrite; sleep 1; rtk_hciattach -n -s 115200 /dev/ttyS8 rtk_h5 &
# sleep 2
# amixer -c 0 sset 'Playback Path' SPK
# amixer -c 0 sset 'Speaker' on
# amixer -c 0 sset 'Headphone' off
# sleep 2

python - <<'PY' || echo "警告: 无法播放 music/startdemo.wav"
import time
import pygame

sound = 'music/startdemo.wav'
pygame.mixer.init()
pygame.mixer.music.load(sound)
pygame.mixer.music.play()
deadline = time.time() + 10
while pygame.mixer.music.get_busy() and time.time() < deadline:
    time.sleep(0.05)
pygame.mixer.music.stop()
PY

# 运行主程序
python demo.py
