# Around Demo 5 项目交接文档

更新时间：2026-05-27

本文以当前仓库代码为准，用于项目交接、部署复现、问题定位和后续开发。若文档与代码冲突，以代码为最终依据，并优先检查 `demo.py`、`fsm.py`、`data_visualizer.py`、`docker-compose.yml`。

## 1. 项目概览

Around Demo 5 是一个桌面情绪交互装置原型。它通过 BLE 穿戴设备采集心率、血氧、RRI、陀螺仪数据，通过霍尔/底座串口判断装置是否被拿起或归位，并通过前端页面展示情绪、生理指标和呼吸训练状态。系统支持灯光、震动、音频和底座动作联动。

当前默认入口是：

```python
# demo.py
Fatigue = dot(data_source='ppg')
```

因此当前主流程默认只启用 PPG/BLE 数据源。雷达驱动仍在仓库中，只有把入口改为 `dot(data_source='radar')` 或 `dot(data_source='both')` 时，`fsm.py` 才会初始化 `MicRadar(port='/dev/ttyS3')`。

## 2. 一句话启动链路

```text
docker compose up -d
  -> start.sh
     -> python demo.py
        -> setup_logging() 写 demo.log
        -> dot(data_source='ppg')
        -> BLE 扫描 NEW-GUI-88
        -> PPG 读取 BLE 数据
        -> Flask/Socket.IO 启动在 0.0.0.0:5000
        -> hall.py 读取 /dev/ttyS5
        -> 状态机进入 booting -> baseline -> waiting
```

浏览器访问：

```text
http://<设备IP>:5000
```

## 3. 系统架构

```text
硬件层
  BLE 穿戴设备 NEW-GUI-88
    -> 心率、血氧、RRI、SDNN、陀螺仪/触摸值
  霍尔/底座串口 /dev/ttyS5
    -> 悬浮/归位判断，platform_up/platform_down/platform_breath_open 等控制
  毫米波雷达 /dev/ttyS3
    -> 保留能力，默认 ppg 模式不启动

后端层
  demo.py
    -> transitions 状态机
    -> BLE 灯光/震动/省电指令
    -> pygame 播放 music/*.WAV
    -> 每天 03:00 归档线程
  fsm.py
    -> PPG/雷达数据源初始化
    -> 每秒更新 DataVisualizer
  data_visualizer.py
    -> Flask REST API
    -> Socket.IO 呼吸率推送
    -> 托管 around-front-master/dist2

前端层
  around-front-master
    -> React + TypeScript + Vite
    -> /api/state 拉取后端数据
    -> /api/special_mode 触发 444 呼吸模式
```

## 4. 关键文件职责

| 文件 | 职责 | 接手时最常改的点 |
|---|---|---|
| `demo.py` | 主程序、状态机、线程启动、BLE 行为、音频、底座联动、数据库写入初始化 | BLE 设备名、默认数据源、状态行为、串口路径 |
| `fsm.py` | 数据源选择、PPG/雷达初始化、数据汇总、可视化推送 | `data_source` 逻辑、雷达串口、可视化端口 |
| `ble.py` | BLE 客户端、设备扫描连接、数据帧解析、控制命令发送 | 设备名、特征 UUID、协议解析、重连策略 |
| `ppg.py` | 从 BLE 实例同步 PPG 数据、计算 HRV 频域指标 | HRV 计算逻辑、有效数据判断 |
| `micRadar3.py` | 雷达串口协议解析、心率/呼吸率/体动、HRV 计算 | 雷达端口、帧协议、人员在场判定 |
| `hall.py` | 串口读取霍尔值、发送底座控制字符串 | 串口、阈值联动、底座命令 |
| `data_visualizer.py` | Web 服务、API、WebSocket、前端静态资源托管 | 前端目录、接口字段、假数据逻辑 |
| `rknn_inference.py` | RKNN 情绪模型加载与推理 | 模型路径、输入特征、运行时错误处理 |
| `database/schema.py` | SQLite 表结构 | 表字段和迁移 |
| `database/ppg_saver.py` | 写入 PPG 和雷达心率 | 写入频率、表结构匹配 |
| `database/archive_job.py` | 每日归档 CSV、删除历史数据、VACUUM | 数据库路径和保留天数 |
| `around-front-master/src/api/stateApi.ts` | 前端 REST API 封装 | 后端字段映射 |
| `around-front-master/src/api/socketService.ts` | 前端 Socket.IO 客户端 | 连接地址和事件名 |
| `start.sh` | 容器入口 | 是否启用配网、蓝牙初始化、音频初始化 |

## 5. 当前硬件配置

| 硬件 | 当前配置 | 代码位置 | 说明 |
|---|---|---|---|
| BLE 穿戴设备 | `NEW-GUI-88` | `demo.py` | `BLE(device_name="NEW-GUI-88")` |
| 霍尔/底座 | `/dev/ttyS5` | `demo.py` | `hall(port='/dev/ttyS5')` |
| 毫米波雷达 | `/dev/ttyS3` | `fsm.py` | 仅 `data_source` 为 `radar`/`both` 时启用 |
| Flask 服务 | `0.0.0.0:5000` | `fsm.py`、`data_visualizer.py` | host 网络下直接用设备 IP 访问 |
| 前端静态目录 | `around-front-master/dist2` | `data_visualizer.py` | 当前不是 `dist` |

迁移到新设备时，第一优先级是核对 `ls /dev/ttyS*`、BLE 设备广播名、蓝牙适配器状态、音频输出和 RKNN runtime。

## 6. 部署步骤

### 6.1 Docker 方式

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

进入容器：

```bash
docker exec -it around_demo6 bash
```

查看日志：

```bash
docker compose logs -f
tail -f demo.log
```

### 6.2 Docker 配置说明

`docker-compose.yml` 的关键配置：

| 配置 | 当前值 | 作用 |
|---|---|---|
| `image` | `around_demo:v6` | 构建出的镜像名 |
| `container_name` | `around_demo6` | 容器名 |
| `restart` | `always` | 设备重启后自动拉起 |
| `network_mode` | `host` | 容器使用宿主机网络，便于 BLE/前端访问 |
| `privileged` | `true` | 访问串口、蓝牙、NPU 等设备 |
| `./:/app` | 挂载项目目录 | 代码和产物与宿主机同步 |
| `/var/run/dbus:/var/run/dbus:ro` | 挂载系统 D-Bus | BLE 需要 |
| `/var/lib/bluetooth:/var/lib/bluetooth` | 挂载蓝牙状态 | 保留绑定/缓存 |
| `./librknnrt.so:/usr/lib/librknnrt.so:ro` | 挂载 RKNN runtime | RKNN 推理需要 |

### 6.3 本地开发方式

后端：

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python demo.py
```

前端：

```bash
cd around-front-master
npm install
npm run dev
```

构建前端：

```bash
cd around-front-master
npm run build
```

重要：当前后端托管 `around-front-master/dist2`。`npm run build` 默认输出 `dist`，如果需要让后端托管新构建产物，要修改 `data_visualizer.py` 中的 `NEW_FRONTEND_DIR` 或同步产物目录。

## 7. Python 依赖与系统依赖

Python 依赖在 `requirements.txt` 中，包括：

| 类别 | 依赖 |
|---|---|
| BLE | `bleak`, `dbus-fast`, `dbus-python`, `PyGObject` |
| Web | `Flask`, `flask-socketio`, `Werkzeug` |
| 数据计算 | `numpy`, `scipy`, `pandas`, `neurokit2`, `pyhrv`, `nolds` |
| 音频 | `pygame` |
| 串口 | `pyserial` |
| 状态机 | `transitions` |
| RKNN | `rknn-toolkit-lite2` |

Dockerfile 安装的系统依赖包括 `bluez`、`dbus`、`network-manager`、`rfkill`、`libsndfile1`、`libgirepository1.0-dev`、`libcairo2-dev` 等。BLE 或 PyGObject 失败时，先看这些包是否安装成功。

## 8. 状态机说明

状态机由 `demo.py` 的 `transitions.Machine` 管理。

| 状态 | 进入行为 | 退出/转换 |
|---|---|---|
| `booting` | 初始状态 | `start -> baseline` |
| `baseline` | 底座下降、播放 `music/start.WAV`、设置白光 | `baseline_done -> waiting` |
| `waiting` | 等待人员检测 | 有人时 `person_detected -> engaged` |
| `engaged` | 设置紫色灯、退出省电、监控陀螺仪/触摸/前端命令 | 手势进入模式，双击前端球进入 444，离开进入 waiting |
| `guiding_mode1` | `s=0,m=7,v=2`，约 8 秒 | 拿起/结束后回 waiting 或 idle |
| `guiding_mode2` | `s=0,m=2,v=1`，约 8 秒 | 拿起/结束后回 waiting 或 idle |
| `guiding_mode3` | `s=0,m=4,v=3`，约 10 秒 | 拿起/结束后回 waiting 或 idle |
| `guiding_fatigue` | `s=0,m=1,v=5`，播放 `music/breath3.WAV`，最多 180 秒 | `guide_finished -> waiting` |
| `desk_idle` | 柔和灯光，每 30 秒轻震，最多 5 分钟 | 有手势进入模式，超时 `idle_done -> standby` |
| `breathing_444` | 底座 `platform_breath_open`，BLE `m=1`，60 秒后关闭 | `breathing_444_done -> engaged` |
| `standby` | 停止音频/灯/震动/跳动，省电，底座下降 | 非悬浮后 `standby_done -> waiting` |

### 手势/触摸触发

`demo.py` 使用 BLE 的 `gyroscope` deque 判断连续值：

| 最近 3 个值 | 触发 |
|---|---|
| 全为 `1` | `need_mode1` |
| 全为 `2` | `need_mode2` |
| 全为 `3` | `need_mode3` |
| 全为 `0` 且超过 10 秒无交互 | `enter_idle` |

PPG 触摸疲劳逻辑：在 `guiding_mode1/2/3` 或 `desk_idle` 中，如果 `ppg_device.heartrate` 连续两次非 0，则进入 `guiding_fatigue`。

### 霍尔阈值与底座动作

当前 `demo.py` 中的 `levitation()` 使用：

| 霍尔值 | 当前行为 |
|---|---|
| 最近两次都在 `300..1000` | 认为悬浮/靠近，设置 `is_levitating=True`，发送 `platform_up` |
| `0..100` | 如之前悬浮则发送 `platform_down`，设置 `is_levitating=False` |
| `2600..3000` | 设置 `is_levitating=True` |
| `>=3400` | 进入 `standby` |

这些阈值和底座固件强相关，新硬件上必须实测。

## 9. BLE 协议摘要

BLE 客户端在 `ble.py`。主要职责：

| 数据 | 存储位置 |
|---|---|
| 心率 | `BLE.hr` |
| 血氧 | `BLE.blood_oxygen` |
| SDNN | `BLE.sdnn` |
| RRI | `BLE.rri` |
| 陀螺仪/触摸 | `BLE.gyroscope` |

常用同步控制方法：

| 方法 | 说明 |
|---|---|
| `message_sync(...)` | 发送原始组合命令，例如 `s=0\r\nm=1\r\nv=5\r\n` |
| `mode_sync(N)` | 设置灯光模式 |
| `shake_sync(N)` | 设置震动 |
| `color_sync(R,G,B)` | 设置 RGB |
| `jump_sync(N)` | 跳动控制 |

常见模式含义来自当前代码注释：

| 命令 | 大致含义 |
|---|---|
| `s=0` | 退出省电 |
| `s=1` | 进入省电 |
| `m=1` | 呼吸灯/呼吸引导 |
| `m=2` | 蓝紫慢流 |
| `m=3` | 关灯 |
| `m=4` | 橙色快流 |
| `m=7` | 随机/暖黄闪烁 |
| `v=0` | 停止震动 |

## 10. 后端 API

### `GET /api/state`

由 `data_visualizer.py` 返回。主要字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `hr` | number[] | 心率序列 |
| `br` | number[] | 呼吸率序列 |
| `hf` | number[] | HF 序列 |
| `lf` | number[] | LF 序列 |
| `sdnn` | number[] | 当前实现中为平滑模拟序列，用于前端压力展示 |
| `spo2` | number[] | 血氧序列，缺省用 98 兜底 |
| `lf_hf_ratio` | number[] | 当前实现中为平滑模拟序列 |
| `lf_hf` | number[] | `lf_hf_ratio` 别名 |
| `arousal` | number[] | 自主神经/情绪展示数据 |
| `valence` | number[] | 恢复力/情绪展示数据 |
| `is_abnormal` | boolean | LF/HF 状态是否异常 |
| `lf_hf_status` | string | `偏高`、`偏低` 或 `正常` |
| `arousal_score` | number | 兼容旧前端的 `[-3,3]` 映射 |
| `valence_score` | number | 兼容旧前端的 `[-3,3]` 映射 |

注意：`data_visualizer.py` 中 `sdnn`、`lf_hf_ratio`、`arousal`、`valence` 有模拟/平滑生成逻辑，并非全部来自真实传感器。若后续要做严肃数据分析，需要先把这些字段改为真实数据链路。

### `POST /api/special_mode`

请求：

```json
{
  "command": "enter_special_mode",
  "timestamp": "2026-05-27T00:00:00.000Z"
}
```

响应成功：

```json
{
  "success": true,
  "message": "Special mode command received and processed"
}
```

如果 `demo.py` 当前状态为 `engaged`，会触发 `enter_breathing_444`。其它状态只记录日志，不进入该模式。

### Socket.IO

事件：

```text
breathing_rate_update
```

payload：

```json
{
  "br": 12,
  "time": 123.4,
  "timestamp": 1710000000.0
}
```

## 11. 前端说明

前端位于 `around-front-master/`。

| 项 | 当前值 |
|---|---|
| 框架 | React 18 + TypeScript |
| 构建工具 | Vite |
| 样式 | Tailwind CSS |
| 图表 | Recharts |
| WebSocket | socket.io-client |
| 开发端口 | `3000` |
| 开发代理 | `/api` 到 `http://localhost:5000` |
| 后端当前托管目录 | `dist2` |

关键入口：

| 文件 | 说明 |
|---|---|
| `src/App.tsx` | 根组件，登录状态和数据预加载 |
| `src/components/MainPage.tsx` | 主页面布局 |
| `src/components/EmotionSphere.tsx` | 情绪球，双击触发特殊模式 |
| `src/components/EmotionModal.tsx` | 生理指标弹窗 |
| `src/api/stateApi.ts` | REST API 封装 |
| `src/api/socketService.ts` | Socket.IO 单例 |

## 12. 数据库与归档

### 12.1 当前表结构

`database/schema.py` 创建：

| 表 | 用途 |
|---|---|
| `user_profile` | 用户资料 |
| `breathing_logs` | 呼吸训练日志 |
| `emotion_history` | 情绪历史 |
| `device_ppg_data` | PPG 数据：`hr`, `blood_oxygen`, `time` |
| `device_mic_radar_data` | 雷达心率：`hr`, `time` |

### 12.2 主程序写入路径

`demo.py` 的 `_get_ppg_saver()` 当前使用：

```text
database/around_local.db
```

`PPGDataSaver` 会向以下表插入数据：

| 方法 | 表 |
|---|---|
| `savePPG(hr, blood_oxygen)` | `device_ppg_data` |
| `saveMicRadar(hr)` | `device_mic_radar_data` |

### 12.3 归档任务

`demo.py` 启动 `_archive_loop()`，每天 03:00 调用 `database.archive_job.archive_previous_day()`。

归档逻辑：

1. 导出前一天 `device_ppg_data` 到 `archive/device_ppg_data_YYYYMMDD.csv`。
2. 导出前一天 `device_mic_radar_data` 到 `archive/device_mic_radar_data_YYYYMMDD.csv`。
3. 删除对应历史数据。
4. 清理超过 10 天的 CSV。
5. 执行 `VACUUM` 并写 `archive/vacuum_duration.log`。

交接风险：`archive_job.py` 当前 `_get_db_path()` 返回根目录 `ayuan_data.db`，而主程序写入 `database/around_local.db`。如果归档是线上必需功能，需要统一这两个路径。

## 13. RKNN 情绪推理

`rknn_inference.py` 使用 `model_cnnlstm_full_int8.rknn`，输入来自最近 60 个 RR 间期，并附加 SDNN、RMSSD 两个特征，形成 `(1, 62)` 的输入。

调用点：

```text
demo.py -> fatigue_breath_guide()
  -> music(..., tick_callback=self.print_current_emotion, tick_interval=5.0)
  -> print_current_emotion()
  -> RKNNEmotionClassifier.infer_from_rr_intervals()
```

常见失败原因：

| 现象 | 可能原因 |
|---|---|
| `rknnlite is not installed` | `rknn-toolkit-lite2` 未安装或环境不对 |
| `RKNN model not found` | 模型文件路径错误或未随项目部署 |
| `init_runtime failed` | RKNN runtime、NPU 驱动或硬件环境不匹配 |
| `RR not enough` | BLE 还没有积累到 60 个 RRI |

## 14. 音频资源

| 文件 | 当前用途 |
|---|---|
| `music/start.WAV` | baseline 阶段播放 |
| `music/breath3.WAV` | 疲劳呼吸引导，最多 180 秒 |
| `music/success.WAV` | 配网/成功提示备用 |
| `music/failure.wav` | 配网/失败提示备用 |
| `music/breath.WAV`, `music/breath2.WAV`, `music/startdemo.wav` | 备用资源 |

音频由 `pygame.mixer` 播放。容器或板卡无声时，检查 ALSA/PulseAudio、设备默认声卡、`pygame.mixer.init()` 是否报错。

## 15. 常见问题排障

### 前端打不开

1. 检查容器是否运行：`docker ps`。
2. 检查 Flask 是否启动：`docker compose logs -f` 或 `tail -f demo.log`。
3. 确认 `around-front-master/dist2/index.html` 存在。
4. 确认访问的是设备 IP 的 `5000` 端口。

### BLE 连接不上

1. 确认设备广播名是 `NEW-GUI-88`。
2. 宿主机执行 `bluetoothctl scan on` 看是否能看到设备。
3. 确认 Docker 使用 host 网络、privileged，并挂载 `/var/run/dbus`。
4. 检查 `demo.log` 中 `ble.py` 的扫描和连接日志。
5. 确认没有其它程序占用同一个 BLE 设备。

### 串口无数据

1. 在宿主机确认设备路径：`ls /dev/ttyS* /dev/ttyUSB*`。
2. 检查当前代码路径：霍尔 `/dev/ttyS5`，雷达 `/dev/ttyS3`。
3. 确认容器 privileged 或设备映射可访问串口。
4. 检查串口波特率是否和固件一致，当前 `hall.py` 和 `micRadar3.py` 都使用 115200。

### 页面有数据但指标看起来不真实

`data_visualizer.py` 为了展示效果对 `sdnn`、`lf_hf_ratio`、`arousal`、`valence` 生成了平滑模拟值。若需要真实指标，需要把这些字段改为来自 `fsm.py` 的 `viz_data`。

### 444 呼吸模式不触发

1. 前端双击情绪球会请求 `/api/special_mode`。
2. 后端只有在状态机当前为 `engaged` 时才会进入 `breathing_444`。
3. 如果处于 `waiting`、`baseline`、`desk_idle`、`standby`，接口仍可能返回成功，但状态不会切换。
4. 看 `demo.log` 中 `[444呼吸模式]` 日志。

### 数据没有归档

1. 归档线程每天 03:00 执行，不是启动即执行。
2. 核对 `archive/` 目录是否生成。
3. 核对数据库路径风险：主程序写 `database/around_local.db`，归档脚本读 `ayuan_data.db`。
4. 可单独运行 `python database/archive_job.py` 做验证，但先确认路径。

## 16. 已知风险与待确认事项

| 风险 | 影响 | 建议 |
|---|---|---|
| 主程序数据库路径与归档数据库路径不一致 | 每日归档可能没有归到真实数据 | 统一到 `database/around_local.db` 或明确线上库路径 |
| Flask 当前托管 `dist2`，Vite 默认构建 `dist` | 前端更新后可能看不到新版本 | 统一构建输出目录或修改 `NEW_FRONTEND_DIR` |
| `data_visualizer.py` 部分指标是假数据 | 数据分析/展示含义不清 | 明确 Demo 展示字段与真实字段 |
| 默认 `data_source='ppg'`，雷达默认不启用 | 接手者可能误以为雷达已在线 | 在部署说明或配置中显式声明 |
| 串口路径写死 | 换板卡后容易失败 | 抽到配置文件或环境变量 |
| BLE 设备名写死 | 换设备后无法连接 | 抽到配置文件或环境变量 |
| `start.sh` 中蓝牙初始化和配网流程被注释 | 线上开机流程依赖宿主机状态 | 确认目标设备是否需要恢复这些步骤 |
| `requirements.txt` 中包含板卡/系统相关依赖 | 普通 PC 安装可能失败 | 本地开发可拆分基础依赖和板卡依赖 |

## 17. 建议的后续整理

1. 新增 `config/settings.json` 或环境变量，管理 BLE 名称、串口、端口、前端目录、数据源。
2. 统一数据库路径，并给归档任务加启动时自检日志。
3. 把真实指标和演示假数据字段拆开，例如 `real_sdnn`、`demo_sdnn`。
4. 给 `/api/state` 增加一个最小契约测试，避免前端字段回归。
5. 把 `dist2` 的来源写入前端构建脚本，减少手工发布风险。
6. 如果雷达要重新上线，给 `data_source` 做启动参数，不再通过改代码切换。

## 18. 快速交接清单

交给下一位同学前建议确认：

- [ ] 目标设备能看到 BLE `NEW-GUI-88`，或已修改为真实设备名。
- [ ] `/dev/ttyS5` 是霍尔/底座串口。
- [ ] 如需雷达，`/dev/ttyS3` 是雷达串口，并已把 `data_source` 改为 `radar` 或 `both`。
- [ ] `docker compose up -d` 后 `demo.log` 没有持续报错。
- [ ] 浏览器能打开 `http://<设备IP>:5000`。
- [ ] 前端双击情绪球时，`demo.log` 出现 `[444呼吸模式]` 日志。
- [ ] 数据库路径和归档策略已经确认。
- [ ] RKNN 推理所需 `model_cnnlstm_full_int8.rknn`、`librknnrt.so` 和 NPU runtime 可用。
