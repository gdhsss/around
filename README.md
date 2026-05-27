# Around Demo 5

多传感器情绪感知交互原型。项目由 Python 后端、React 前端、BLE 穿戴设备、毫米波雷达、霍尔/底座串口设备、RKNN 情绪推理模型和本地 SQLite 数据库组成，目标是在嵌入式 Linux 板卡上运行一个可交互的桌面装置。

本 README 是项目入口；完整交接请看 [docs/HANDOFF.md](docs/HANDOFF.md)。

## 当前运行链路

```text
start.sh
  -> demo.py
     -> BLE("NEW-GUI-88")
     -> FSM(data_source="ppg", viz_port=5000)
        -> ppg.py 读取 BLE 生理数据
        -> data_visualizer.py 启动 Flask + Socket.IO
     -> hall.py 读取 /dev/ttyS5 并控制底座
     -> database/around_local.db 写入 PPG 与雷达心率
     -> 每天 03:00 触发归档任务

浏览器
  -> http://<设备IP>:5000
  -> around-front-master/dist2 由 Flask 托管
```

注意：`demo.py` 当前入口使用 `dot(data_source='ppg')`，所以主流程以 BLE/PPG 为核心数据源；`fsm.py` 仍保留雷达和双源模式，切换入口参数后才会启用毫米波雷达读取。

## 目录结构

| 路径 | 说明 |
|---|---|
| `demo.py` | 主入口，状态机、线程编排、音频、BLE 控制、底座控制、归档线程 |
| `fsm.py` | 数据源初始化、PPG/雷达数据汇总、每秒推送给可视化服务 |
| `ble.py` | BLE 客户端，扫描并连接穿戴设备，解析心率/血氧/RRI/陀螺仪，发送灯光/震动指令 |
| `ppg.py` | 从 `BLE` 实例读取 PPG 数据并计算 LF/HF 等 HRV 指标 |
| `micRadar3.py` | 毫米波雷达串口驱动，当前仅在 `data_source='radar'` 或 `'both'` 时启用 |
| `hall.py` | 霍尔/底座串口驱动，当前主程序使用 `/dev/ttyS5` |
| `data_visualizer.py` | Flask + Socket.IO 服务，托管前端并提供 `/api/state`、`/api/special_mode` |
| `rknn_inference.py` | 使用 `model_cnnlstm_full_int8.rknn` 对 RR 间期做 RKNN 推理 |
| `database/` | SQLite 表结构、连接池、写入器、每日归档任务 |
| `around-front-master/` | React + TypeScript + Vite 前端源码与构建产物 |
| `music/` | 启动、引导、成功/失败提示音 |
| `Dockerfile` | Python 3.9 Bookworm 镜像与系统依赖 |
| `docker-compose.yml` | host 网络、privileged、蓝牙 D-Bus 和项目目录挂载 |
| `start.sh` | 容器启动脚本，当前直接运行 `python demo.py` |

## 硬件与设备名

| 设备 | 当前代码配置 | 配置位置 |
|---|---|---|
| BLE 穿戴设备 | 设备名 `NEW-GUI-88` | `demo.py` 的 `BLE(device_name="NEW-GUI-88")` |
| 霍尔/底座串口 | `/dev/ttyS5` | `demo.py` 的 `hall(port='/dev/ttyS5')` |
| 毫米波雷达串口 | `/dev/ttyS3` | `fsm.py` 的 `MicRadar(port='/dev/ttyS3')` |
| Web 服务 | `0.0.0.0:5000` | `demo.py`/`fsm.py`/`data_visualizer.py` |
| 前端构建目录 | `around-front-master/dist2` | `data_visualizer.py` 的 `NEW_FRONTEND_DIR` |

## Docker 部署

在目标设备上确认蓝牙、串口、音频、NPU 运行时和 `librknnrt.so` 可用后执行：

```bash
docker compose build
docker compose up -d
docker compose logs -f
```

访问：

```text
http://<设备IP>:5000
```

停止：

```bash
docker compose down
```

`docker-compose.yml` 使用 `network_mode: host` 和 `privileged: true`，并挂载宿主机 D-Bus、蓝牙配置、项目目录和日志目录。BLE 在容器内不可用时，优先检查 `/var/run/dbus`、宿主机蓝牙服务、设备名和容器权限。

## 本地开发

后端：

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python demo.py
```

前端开发服务器：

```bash
cd around-front-master
npm install
npm run dev
```

生产构建：

```bash
cd around-front-master
npm run build
```

当前 Flask 托管的是 `around-front-master/dist2`。如果要使用 `npm run build` 生成的 `dist`，需要同步修改 `data_visualizer.py` 的 `NEW_FRONTEND_DIR`，或把构建产物复制/发布到 `dist2`。

## 后端接口

| 接口 | 方法 | 用途 |
|---|---|---|
| `/` | GET | 返回 React 前端入口 |
| `/api/state` | GET | 返回心率、呼吸率、血氧、HRV、情绪/自主神经展示数据 |
| `/api/special_mode` | POST | 前端双击情绪球后发送 `{ "command": "enter_special_mode" }`，后端在 `engaged` 状态进入 444 呼吸模式 |
| Socket.IO `breathing_rate_update` | server emit | 每秒推送最新呼吸率 `{ br, time, timestamp }` |

## 数据与日志

| 文件/目录 | 说明 |
|---|---|
| `demo.log` | 主程序 stdout/stderr 双写日志，启动时追加会话分隔线 |
| `database/around_local.db` | `demo.py` 当前使用的 SQLite 数据库 |
| `archive/` | 每日归档 CSV 与 `vacuum_duration.log`，由代码运行后自动创建 |
| `around-front-master/dist2/` | 当前线上前端静态资源 |
| `model_cnnlstm_full_int8.rknn` | RKNN 情绪分类模型 |
| `librknnrt.so` | RKNN runtime 动态库，compose 中挂载到 `/usr/lib/librknnrt.so` |

## 交接重点

1. 新设备先改设备名和串口路径：`demo.py` 的 BLE 设备名、霍尔串口，`fsm.py` 的雷达串口。
2. 如果只接 BLE/PPG 演示，保持 `demo.py` 的 `dot(data_source='ppg')`。
3. 如果要启用雷达，改成 `radar` 或 `both`，并确认 `/dev/ttyS3` 可读。
4. 如果前端重新构建，确认 Flask 托管目录仍然指向实际构建产物。
5. 如果数据库归档要投入使用，需要核对 `database/archive_job.py` 的数据库路径；当前归档脚本使用根目录 `ayuan_data.db`，而主程序写入 `database/around_local.db`，这是一个需要修正或确认的交接风险。

完整说明、状态机和排障清单见 [docs/HANDOFF.md](docs/HANDOFF.md)。
