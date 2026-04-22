import io
import math
import time
import threading
import os
from collections import deque
from flask import Flask, Response, jsonify, send_from_directory, request
from flask_socketio import SocketIO, emit
from matplotlib.backends.backend_agg import FigureCanvasAgg as FigureCanvas
from matplotlib.figure import Figure
import matplotlib
import matplotlib.pyplot as plt
import numpy as np
from scipy.interpolate import make_interp_spline
matplotlib.use('Agg')

# Configure matplotlib font preferences
matplotlib.rcParams['font.family'] = 'sans-serif'
matplotlib.rcParams['font.sans-serif'] = ['DejaVu Sans', 'Arial Unicode MS', 'Noto Sans CJK SC']
matplotlib.rcParams['axes.unicode_minus'] = False  # ensure minus sign displays correctly

# 前端目录配置
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
NEW_FRONTEND_DIR = os.path.join(BASE_DIR, 'around-front-master', 'dist2')


class DataVisualizer:
    """Real-time data visualizer"""
    
    def __init__(self, max_data_points=100, plot_refresh_fps=10, port=5000):
        """
        Initialize the data visualizer

        Args:
            max_data_points: maximum number of data points shown on plots
            plot_refresh_fps: refresh rate of the animated plots (frames per second)
            port: Flask server port
        """
        self.max_data_points = max_data_points
        self.plot_refresh_fps = plot_refresh_fps
        self.port = port
        
        # 使用线程锁来确保在读写数据时不会发生冲突
        self.data_lock = threading.Lock()
        
        # 使用deque可以高效地在末尾添加新数据并从开头删除旧数据
        self.data_history = {
            'hr': deque(maxlen=max_data_points),
            'br': deque(maxlen=max_data_points),
            'lf_hf_ratio': deque(maxlen=max_data_points),
            'hf': deque(maxlen=max_data_points),
            'lf': deque(maxlen=max_data_points),
            'sdnn': deque(maxlen=max_data_points),
            'spo2': deque(maxlen=max_data_points),  # 血氧饱和度
            'arousal': deque(maxlen=max_data_points),
            'valence': deque(maxlen=max_data_points),
            'time': deque(maxlen=max_data_points)
        }
        
        # LF/HF 比值
        self.lf_hf_ratio = 1.0  # 默认比值
        # 用于显示基线与常模对比的评估状态（例如：'偏高','正常','偏低'）
        self.lf_hf_status = None
        self.is_abnormal_state = False  # 标记是否处于异常状态（用于改变心率呼吸图表颜色）
        
        self.start_time = time.time()
        
        frontend_index = os.path.join(NEW_FRONTEND_DIR, 'index.html')
        if not os.path.exists(frontend_index):
            raise FileNotFoundError(f"前端入口不存在: {frontend_index}")

        print(f"[INFO] 使用前端目录: {NEW_FRONTEND_DIR}")
        self.app = Flask(__name__,
                        static_folder=NEW_FRONTEND_DIR,
                        static_url_path='')
        
        # 创建 SocketIO 实例（支持 WebSocket）
        self.socketio = SocketIO(self.app, cors_allowed_origins="*", async_mode='threading')
        self._setup_routes()
        self._setup_socketio()
        
        # Flask应用线程
        self.server_thread = None
        self.running = False
        # WebSocket 推送线程
        self.ws_push_thread = None

    @staticmethod
    def _is_finite_number(value):
        try:
            return math.isfinite(float(value))
        except (TypeError, ValueError):
            return False

    @staticmethod
    def _clamp(value, min_value, max_value):
        return max(min_value, min(max_value, value))

    def _sanitize_number(self, value, fallback):
        if self._is_finite_number(value):
            return float(value)
        return float(fallback)

    def _sanitize_series(self, values, fallback):
        sanitized = []
        last_valid = float(fallback)
        for value in values:
            if self._is_finite_number(value):
                last_valid = float(value)
            sanitized.append(last_valid)
        return sanitized

    def _generate_fake_emotion_values(self, current_time):
        # 平滑的假数据，避免页面每次轮询时出现突兀跳变
        arousal = 58.0 + 18.0 * math.sin(current_time / 12.0) + 6.0 * math.sin(current_time / 4.5 + 0.8)
        valence = 54.0 + 14.0 * math.cos(current_time / 15.0 + 0.4) + 5.0 * math.sin(current_time / 6.5)
        return (
            round(self._clamp(arousal, 0.0, 100.0), 1),
            round(self._clamp(valence, 0.0, 100.0), 1),
        )

    def _generate_fake_sdnn_value(self, current_time):
        # 前端会用 SDNN 反推压力水平，这里返回平滑的假值。
        sdnn = 95.0 + 24.0 * math.sin(current_time / 18.0 + 0.6) + 9.0 * math.sin(current_time / 5.2)
        return round(self._clamp(sdnn, 35.0, 165.0), 1)

    def _generate_fake_lf_hf_ratio(self, current_time):
        # 前端会直接展示 LF/HF 比值，这里保持在常见区间内缓慢波动。
        ratio = 1.6 + 0.55 * math.sin(current_time / 20.0 + 1.1) + 0.18 * math.sin(current_time / 6.8 + 0.3)
        return round(self._clamp(ratio, 0.6, 3.2), 2)

    @staticmethod
    def _build_fake_series_from_time(times, generator):
        if not times:
            return []
        return [generator(t) for t in times]

    @staticmethod
    def _percent_to_emotion_score(value):
        return round((float(value) / 100.0) * 6.0 - 3.0, 3)

    def _ensure_affect_sample_locked(self, current_time):
        arousal, valence = self._generate_fake_emotion_values(current_time)

        if len(self.data_history['arousal']) == 0:
            self.data_history['arousal'].append(arousal)
        if len(self.data_history['valence']) == 0:
            self.data_history['valence'].append(valence)

        return arousal, valence
    
    def update_data(self, data_dict):
        """
        更新数据到可视化器
        
        Args:
            data_dict: 包含 hr, br, LF, HF 的字典
        """
        # 获取当前时间戳（相对于程序开始的时间）
        current_time = time.time() - self.start_time
        
        # 使用锁来安全地更新共享数据
        with self.data_lock:
            self.data_history['time'].append(current_time)
            for key in ['hr', 'br', 'spo2']:
                # 如果数据中缺少某个值，就用最后一个值填充，避免图像断裂
                last_value = self.data_history[key][-1] if len(self.data_history[key]) > 0 else 0
                value = data_dict.get(key, last_value)
                
                # # 对血氧值进行范围限制：小于80取80，大于100取100
                # if key == 'spo2' and value is not None:
                #     value = max(80, min(100, float(value)))
                
                self.data_history[key].append(float(value) if value is not None else last_value)
            
            # 更新 HF 和 LF 数据
            for key in ['hf', 'lf']:
                last_value = self.data_history[key][-1] if len(self.data_history[key]) > 0 else 0
                value = data_dict.get(key.upper(), last_value)
                self.data_history[key].append(float(value) if value is not None else last_value)
            
            # 更新 SDNN 数据
            last_sdnn = self.data_history['sdnn'][-1] if len(self.data_history['sdnn']) > 0 else 50
            sdnn_value = data_dict.get('SDNN', last_sdnn)
            self.data_history['sdnn'].append(self._sanitize_number(sdnn_value, last_sdnn))
            
            # 计算 LF/HF 比值
            lf_value = data_dict.get('LF', None)
            hf_value = data_dict.get('HF', None)
            
            if lf_value is not None and hf_value is not None and hf_value > 0:
                ratio = lf_value / hf_value
                ratio = self._sanitize_number(ratio, self.lf_hf_ratio)
                self.lf_hf_ratio = ratio
                self.data_history['lf_hf_ratio'].append(ratio)
                
                # 自动判断是否为异常状态（如果没有通过set_lf_hf_assessment设置）
                if self.lf_hf_status is None:
                    norm_mean = 2.79
                    norm_std = 3.20
                    low_threshold = max(0, norm_mean - norm_std)
                    high_threshold = norm_mean + norm_std
                    
                    if ratio <= low_threshold or ratio >= high_threshold:
                        self.is_abnormal_state = True
                    else:
                        self.is_abnormal_state = False
            else:
                last_ratio = self.data_history['lf_hf_ratio'][-1] if len(self.data_history['lf_hf_ratio']) > 0 else 1.0
                self.lf_hf_ratio = last_ratio
                self.data_history['lf_hf_ratio'].append(last_ratio)

            arousal_value = data_dict.get('arousal', data_dict.get('Arousal'))
            valence_value = data_dict.get('valence', data_dict.get('Valence'))
            fake_arousal, fake_valence = self._generate_fake_emotion_values(current_time)
            self.data_history['arousal'].append(self._sanitize_number(arousal_value, fake_arousal))
            self.data_history['valence'].append(self._sanitize_number(valence_value, fake_valence))

    
    def _setup_routes(self):
        """Setup Flask routes"""
        
        @self.app.route('/')
        def index():
            return send_from_directory(NEW_FRONTEND_DIR, 'index.html')
        
        # React SPA 路由支持 - 所有非 API、非静态资源的路由都返回 index.html
        @self.app.route('/assets2/<path:filename>')
        def serve_legacy_assets_alias(filename):
            legacy_assets_dir = os.path.join(NEW_FRONTEND_DIR, 'assets')
            legacy_asset_path = os.path.join(legacy_assets_dir, filename)
            if os.path.exists(legacy_asset_path) and os.path.isfile(legacy_asset_path):
                return send_from_directory(legacy_assets_dir, filename)
            return ('', 404)

        @self.app.route('/<path:path>')
        def serve_spa(path):
            # 如果请求的是静态文件，直接返回
            full_path = os.path.join(NEW_FRONTEND_DIR, path)
            if os.path.exists(full_path) and os.path.isfile(full_path):
                return send_from_directory(NEW_FRONTEND_DIR, path)
            # 否则返回 index.html（SPA 路由）
            return send_from_directory(NEW_FRONTEND_DIR, 'index.html')

        @self.app.route('/api/state')
        def api_state():
            with self.data_lock:
                current_time = time.time() - self.start_time
                fake_arousal, fake_valence = self._ensure_affect_sample_locked(current_time)
                time_series = list(self.data_history['time'])
                fake_sdnn_series = self._build_fake_series_from_time(
                    time_series,
                    self._generate_fake_sdnn_value,
                )
                fake_lf_hf_series = self._build_fake_series_from_time(
                    time_series,
                    self._generate_fake_lf_hf_ratio,
                )

                latest_fake_lf_hf = fake_lf_hf_series[-1] if fake_lf_hf_series else self._generate_fake_lf_hf_ratio(current_time)
                if latest_fake_lf_hf >= 2.3:
                    fake_lf_hf_status = '偏高'
                elif latest_fake_lf_hf <= 0.9:
                    fake_lf_hf_status = '偏低'
                else:
                    fake_lf_hf_status = '正常'

                payload = {
                    'hr': self._sanitize_series(self.data_history['hr'], 0),
                    'br': self._sanitize_series(self.data_history['br'], 0),
                    'hf': self._sanitize_series(self.data_history['hf'], 0),
                    'lf': self._sanitize_series(self.data_history['lf'], 0),
                    'sdnn': fake_sdnn_series,
                    'spo2': self._sanitize_series(self.data_history['spo2'], 98),
                    'lf_hf_ratio': fake_lf_hf_series,
                    'arousal': self._sanitize_series(self.data_history['arousal'], fake_arousal),
                    'valence': self._sanitize_series(self.data_history['valence'], fake_valence),
                    'time': time_series,
                }
                payload['lf_hf_status'] = fake_lf_hf_status
                payload['is_abnormal'] = fake_lf_hf_status != '正常'
                # 添加 lf_hf 作为 lf_hf_ratio 的别名，方便前端访问
                payload['lf_hf'] = payload.get('lf_hf_ratio', [])
                # 为不同前端实现提供更直接的别名
                payload['autonomic_activity'] = payload['arousal'][-1] if payload['arousal'] else fake_arousal
                payload['stress_recovery'] = payload['valence'][-1] if payload['valence'] else fake_valence
                payload['autonomicActivity'] = payload['autonomic_activity']
                payload['stressRecovery'] = payload['stress_recovery']
                # 兼容当前 dist 前端：它读取的是 *_score，并按 [-3, 3] -> [0, 100] 映射
                payload['arousal_score'] = self._percent_to_emotion_score(payload['autonomic_activity'])
                payload['valence_score'] = self._percent_to_emotion_score(payload['stress_recovery'])
            return jsonify(payload)
        
        @self.app.route('/api/special_mode', methods=['POST'])
        def api_special_mode():
            """
            接收前端双击情绪球时发送的特殊模式命令
            """
            try:
                data = request.get_json() if request.is_json else {}
                command = data.get('command', 'enter_special_mode')
                timestamp = data.get('timestamp', '')
                
                print(f"[INFO] Received special mode command: {command} at {timestamp}")
                
                # 通知 demo.py 进入特殊模式
                if hasattr(self, 'special_mode_callback') and self.special_mode_callback:
                    self.special_mode_callback(command)
                    return jsonify({
                        'success': True,
                        'message': 'Special mode command received and processed'
                    })
                else:
                    # 如果没有设置回调，将命令存储起来供 demo.py 轮询
                    self.pending_special_mode_command = command
                    return jsonify({
                        'success': True,
                        'message': 'Special mode command received (pending)'
                    })
            except Exception as e:
                print(f"[ERROR] Failed to process special mode command: {e}")
                return jsonify({
                    'success': False,
                    'message': str(e)
                }), 500
    
    def _setup_socketio(self):
        """Setup WebSocket event handlers"""
        
        @self.socketio.on('connect')
        def handle_connect():
            print("[INFO] WebSocket client connected")
            emit('connected', {'status': 'connected'})
        
        @self.socketio.on('disconnect')
        def handle_disconnect():
            print("[INFO] WebSocket client disconnected")
    
    def _ws_push_breathing_rate(self):
        """后台线程：每秒推送呼吸频率数据"""
        while self.running:
            try:
                with self.data_lock:
                    # 获取最新的呼吸频率值
                    if len(self.data_history['br']) > 0:
                        latest_br = self.data_history['br'][-1]
                        latest_time = self.data_history['time'][-1] if len(self.data_history['time']) > 0 else 0
                        
                        # 通过 WebSocket 推送数据
                        self.socketio.emit('breathing_rate_update', {
                            'br': latest_br,
                            'time': latest_time,
                            'timestamp': time.time()
                        })
                time.sleep(1.0)  # 每秒推送一次
            except Exception as e:
                print(f"[ERROR] WebSocket push error: {e}")
                time.sleep(1.0)
        
    def start_server(self):
        """启动Flask服务器和WebSocket推送线程"""
        if not self.running:
            self.running = True
            
            # 启动 WebSocket 推送线程（每秒推送呼吸频率）
            self.ws_push_thread = threading.Thread(
                target=self._ws_push_breathing_rate,
                daemon=True
            )
            self.ws_push_thread.start()
            print("[INFO] WebSocket breathing rate push thread started")
            
            # 启动 Flask + SocketIO 服务器
            self.server_thread = threading.Thread(
                target=lambda: self.socketio.run(
                    self.app, 
                    host='0.0.0.0', 
                    port=self.port, 
                    debug=False,
                    allow_unsafe_werkzeug=True
                ),
                daemon=True
            )
            self.server_thread.start()
            print(f"[INFO] Data visualizer server started with WebSocket support, access at: http://localhost:{self.port}")

    def set_lf_hf_assessment(self, ratio, status=None):
        """External interface: set LF/HF ratio and assessment status.

        ratio: numeric value or None
        status: assessment string (e.g. 'High', 'Normal', 'Low' or 'HIGH SNS')
        """
        with self.data_lock:
            if ratio is not None:
                self.lf_hf_ratio = float(ratio)
            else:
                self.lf_hf_ratio = None
            self.lf_hf_status = status
            
            # 判断是否为异常状态
            if status is not None:
                status_lower = status.lower()
                # 如果状态包含 '偏高'、'偏低'、'high'、'low' 等关键词，标记为异常
                if ('偏高' in status or '偏低' in status or 
                    'high' in status_lower or 'low' in status_lower or
                    'sns dominant' in status_lower or 'pns dominant' in status_lower):
                    # 但排除 'normal' 和 '正常'
                    if 'normal' not in status_lower and '正常' not in status:
                        self.is_abnormal_state = True
                    else:
                        self.is_abnormal_state = False
                else:
                    self.is_abnormal_state = False
            else:
                # 如果没有状态，根据ratio值判断
                if ratio is not None:
                    # 使用与仪表盘相同的阈值
                    norm_mean = 2.79
                    norm_std = 3.20
                    low_threshold = max(0, norm_mean - norm_std)
                    high_threshold = norm_mean + norm_std
                    
                    if ratio <= low_threshold or ratio >= high_threshold:
                        self.is_abnormal_state = True
                    else:
                        self.is_abnormal_state = False
                else:
                    self.is_abnormal_state = False
    
    def stop_server(self):
        """Stop Flask server"""
        self.running = False
        print("[INFO] Data visualizer server stopped")
    
    def is_running(self):
        """检查服务器是否运行中"""
        return self.running
