import os
import pygame
import sys
import threading
import time
from datetime import datetime, timedelta
from transitions import Machine, State

from ble import BLE
from fsm import FSM
from hall import hall
from rknn_inference import RKNNEmotionClassifier

APP_DIR = os.path.dirname(os.path.abspath(__file__))


def _seconds_until_next_run(hour=3, minute=0):
    """返回距离下次执行时间（默认每天 03:00）的秒数。"""
    now = datetime.now()
    next_run = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if next_run <= now:
        next_run += timedelta(days=1)
    return (next_run - now).total_seconds()


def _archive_loop():
    """后台循环：每天到点执行前一天数据归档（CSV + 删历史 + VACUUM），并记录压缩时长。"""
    while True:
        time.sleep(_seconds_until_next_run(3, 0))
        try:
            from database.archive_job import archive_previous_day
            archive_previous_day()
        except Exception as e:
            print(f"[archive_job] 定时归档异常: {e}")


def setup_logging():
    """将所有标准输出和标准错误重定向到 demo.log 文件，同时保留控制台输出，便于后续查找报错。"""
    log_dir = os.path.dirname(os.path.abspath(__file__))
    log_path = os.path.join(log_dir, 'demo.log')
    log_file = open(log_path, 'a', encoding='utf-8')

    log_file.write(f"\n{'='*60}\n=== 会话开始 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} ===\n{'='*60}\n")
    log_file.flush()

    class TeeOutput:
        """将输出同时写入文件和控制台"""

        def __init__(self, file_obj, stream):
            self.file = file_obj
            self.stream = stream

        def write(self, data):
            self.file.write(data)
            if '\n' in data or '\r' in data:
                self.file.flush()
            self.stream.write(data)

        def flush(self):
            self.file.flush()
            self.stream.flush()

    sys.stdout = TeeOutput(log_file, sys.__stdout__)
    sys.stderr = TeeOutput(log_file, sys.__stderr__)


def _get_ppg_saver():
    """若 database 可用则创建连接池与 PPGDataSaver（仅保存当前最新一条），否则返回 None。"""
    try:
        from database.db_manager import DBManager
        from database.connection_pool import ConnectionPool
        from database.schema import init_tables
        from database.sqlite_utils import SQLiteHelper
        from database.ppg_saver import PPGDataSaver
        from database.main import get_device_key
        db_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "database/around_local.db")
        print(f"[demo] 使用数据库 {db_path}")
        manager = DBManager(db_path, get_device_key())
        pool = ConnectionPool(manager)
        conn = manager.get_connection()
        init_tables(conn)
        manager.close_connection(conn)
        helper = SQLiteHelper(pool)
        return PPGDataSaver(helper)
    except Exception as e:
        print(f"PPG SQLite 保存未启用: {e}")
        return None


class dot():
    def __init__(self, data_source='ppg'):
        ppg_saver = _get_ppg_saver()
        self.ble = BLE(device_name="NEW-GUI-88", ppg_saver=ppg_saver)
        self.fsm = FSM(data_source=data_source, enable_visualization=True, viz_port=5000, ble_instance=self.ble,
                       radar_hr_saver=ppg_saver)
        self.ppg_touch_trigger_states = {
            'guiding_mode1',
            'guiding_mode2',
            'guiding_mode3',
            'desk_idle',
        }
        self.ppg_touch_transition_states = {
            'guiding_mode1',
            'guiding_mode2',
            'guiding_mode3',
            'desk_idle',
        }
        self.ppg_touch_consecutive_hits = 0
        self.is_here = False
        self.le = True
        self.is_levitating = False
        self.last_interaction_ts = time.time()
        self.idle_mode_running = False
        self.emotion_classifier = None
        self.hall = hall(port='/dev/ttyS5')

        pygame.mixer.init()

        states = [
            State(name='booting'),
            State(name='baseline', on_enter=['_enter_baseline'], on_exit=['stop_music']),
            State(name='waiting', on_enter=['_enter_waiting']),
            State(name='engaged', on_enter=['_enter_engaged']),
            State(name='guiding_fatigue', on_enter=['_enter_guiding_fatigue'], on_exit=['stop_music']),
            State(name='guiding_mode1', on_enter=['_enter_guiding_mode1']),
            State(name='guiding_mode2', on_enter=['_enter_guiding_mode2']),
            State(name='guiding_mode3', on_enter=['_enter_guiding_mode3']),
            State(name='desk_idle', on_enter=['_enter_desk_idle_mode']),
            State(name='standby', on_enter=['_enter_standby']),
            State(name='breathing_444', on_enter=['_enter_breathing_444']),
        ]

        transitions = [
            {'trigger': 'start', 'source': 'booting', 'dest': 'baseline'},
            {'trigger': 'baseline_done', 'source': 'baseline', 'dest': 'waiting'},
            {'trigger': 'person_detected', 'source': 'waiting', 'dest': 'engaged'},
            {'trigger': 'lost_person', 'source': ['engaged', 'guiding_fatigue', 'guiding_mode1', 'guiding_mode2', 'guiding_mode3', 'desk_idle', 'breathing_444'], 'dest': 'waiting'},
            {'trigger': 'need_fatigue', 'source': ['engaged', 'guiding_mode1', 'guiding_mode2', 'guiding_mode3', 'desk_idle'], 'dest': 'guiding_fatigue'},
            {'trigger': 'need_mode1', 'source': ['engaged', 'desk_idle'], 'dest': 'guiding_mode1'},
            {'trigger': 'need_mode2', 'source': ['engaged', 'desk_idle'], 'dest': 'guiding_mode2'},
            {'trigger': 'need_mode3', 'source': ['engaged', 'desk_idle'], 'dest': 'guiding_mode3'},
            {'trigger': 'enter_idle', 'source': ['guiding_mode1', 'guiding_mode2', 'guiding_mode3', 'engaged'], 'dest': 'desk_idle'},
            {'trigger': 'idle_done', 'source': 'desk_idle', 'dest': 'standby'},
            {'trigger': 'idle_waiting', 'source': 'desk_idle', 'dest': 'waiting'},  # 空闲-->等待
            {'trigger': 'guide_finished', 'source': ['guiding_fatigue', 'guiding_mode1', 'guiding_mode2', 'guiding_mode3'], 'dest': 'waiting'},
            {'trigger': 'enter_standby', 'source': ['booting', 'baseline', 'waiting', 'engaged', 'guiding_fatigue', 'guiding_mode1', 'guiding_mode2', 'guiding_mode3', 'desk_idle', 'breathing_444'], 'dest': 'standby'},
            {'trigger': 'standby_done', 'source': 'standby', 'dest': 'waiting'},
            {'trigger': 'enter_breathing_444', 'source': 'engaged', 'dest': 'breathing_444'},
            {'trigger': 'breathing_444_done', 'source': 'breathing_444', 'dest': 'engaged'},
        ]

        self.machine = Machine(
            model=self,
            states=states,
            transitions=transitions,
            initial='booting',
            auto_transitions=False,
            ignore_invalid_triggers=True,
            queued=True,
        )

    def _radar(self):
        return getattr(self.fsm, 'radar', None)

    def waiting_to_start(self):
        radar = self._radar()
        if radar is None:
            print('radar not available, skipping radar-based waiting check')
            time.sleep(2)
            self.is_here = True
            if self.ble.is_connected:
                print("BLE device connected successfully.")
                print("light set to blue")
            return

        start = time.time()
        while time.time() - start < 6:
            if len(radar.heart_rate) > 0:
                x = len(radar.heart_rate)
                time.sleep(2)
                if len(radar.heart_rate) <= x:
                    break
            print(f'past time:{time.time() - start}')
            time.sleep(2)
        if time.time() - start >= 6:
            self.is_here = True
            if self.ble.is_connected:
                print("BLE device connected successfully.")
                # time.sleep(1)
                print("light set to blue")

    def start_services(self):
        self.fsm.run()
        threading.Thread(target=self.levitation, daemon=True).start()
        threading.Thread(target=self.monitor_here, daemon=True).start()
        threading.Thread(target=self._monitor_ppg_touch_for_fatigue, daemon=True).start()
        threading.Thread(target=_archive_loop, daemon=True).start()
        # 设置444呼吸模式命令回调
        if self.fsm.visualizer:
            self.fsm.visualizer.special_mode_callback = self._handle_breathing_444_command
        # 启动444呼吸模式命令监控线程（用于轮询检查）
        threading.Thread(target=self._monitor_breathing_444_commands, daemon=True).start()
        print("started reading data")

    def monitor_here(self,):
        print('start monitor here')
        last_presence = None
        while 1:
            radar = self._radar()
            if radar is not None:
                # Use radar heartbeat freshness instead of deque length (len stops growing at maxlen).
                last_hr_ts = getattr(radar, '_last_hr_time', 0)
                fresh = (time.time() - last_hr_ts) < 8  # consider present if new HR within 8s
            else:
                fresh = True

            # Without radar hardware, keep the flow moving as if a person is present.
            self.is_here = fresh
            if self.is_here:
                print('some one is here')
            else:
                print('nobody')

            if self.is_here != last_presence:
                last_presence = self.is_here
                if self.is_here and self.state == 'waiting':
                    self.person_detected()
                if (not self.is_here) and self.state in ['engaged', 'guiding_fatigue', 'guiding_mode1', 'guiding_mode2', 'guiding_mode3']:
                    self.lost_person()
            time.sleep(2)

    def _mark_interaction(self):
        self.last_interaction_ts = time.time()

    def _monitor_ppg_touch_for_fatigue(self):
        print('[PPG触摸检测] monitor started')
        while True:
            try:
                if self.state not in self.ppg_touch_trigger_states:
                    self.ppg_touch_consecutive_hits = 0
                    time.sleep(1)
                    continue

                ppg_device = getattr(self.fsm, 'ppg_device', None)
                if ppg_device is None:
                    self.ppg_touch_consecutive_hits = 0
                    time.sleep(1)
                    continue

                heartrate = getattr(ppg_device, 'heartrate', 0) or 0
                if heartrate != 0:
                    self.ppg_touch_consecutive_hits += 1
                    print(f'[PPG触摸检测] heartrate={heartrate}, consecutive={self.ppg_touch_consecutive_hits}')
                else:
                    self.ppg_touch_consecutive_hits = 0

                if self.ppg_touch_consecutive_hits >= 2:
                    self.ppg_touch_consecutive_hits = 0
                    if self.state in self.ppg_touch_transition_states:
                        print(f'[PPG触摸检测] enter guiding_fatigue from {self.state}')
                        self.need_fatigue()
            except Exception as e:
                print(f'[PPG触摸检测] error: {e}')
                self.ppg_touch_consecutive_hits = 0
            time.sleep(1)

    # 检测霍尔值
    def levitation(self,):
        print('start levitation monitor')
        self.hall.connect()
        self.hall.start_continuous_reading()
        start = time.time()
        while 1:
            if self.le == True:
                if self.hall.hall_value:
                    # print(f'Read hall:{self.hall.hall_value[-1]}')
                    if (
                            len(self.hall.hall_value) >= 2
                            and 300 <= self.hall.hall_value[-1] <= 1000
                            and 300 <= self.hall.hall_value[-2] <= 1000
                        ):
                        if self.state != 'standby' and self.state != 'breathing_444':
                            if not self.is_levitating:
                                self.ble.color_sync(78, 58, 158)
                            self.is_levitating = True
                            # self.hall.write_string('coil_flag=1')
                             #这里改成sleep 5
                            self.hall.write_string('platform_up')
                            # self.music('music/start.WAV', interrupt=False, max_duration=10)
                            time.sleep(4)
                    elif self.hall.hall_value[-1] >= 0 and self.hall.hall_value[-1] <= 100:
                        if self.is_levitating== True:
                            self.hall.write_string('platform_down')
                        time.sleep(4)
                        self.is_levitating = False
                    elif self.hall.hall_value[-1] >= 2600 and self.hall.hall_value[-1] <= 3000:
                        self.is_levitating = True
                    elif self.hall.hall_value[-1]>= 3400:
                        if self.state != 'standby':
                            self.enter_standby()

                    if time.time() - start > 10:
                        start = time.time()
                        print(f'Read hall:{self.is_levitating}')
                    time.sleep(0.1)

    def mode1(self):
        print('mode1')
        # if self.is_levitating:
        #     self.guide_finished()
        #     return
        # self.ble.message_sync('s=0')  # 进入非省电状态
        # time.sleep(0.5)
        duration = 8.0
        start = time.time()
        # self.ble.mode_sync(7)  # warm yellow flash
        # time.sleep(0.5)
        # self.ble.shake_sync(2)
        self.ble.message_sync('s=0\r\nm=7\r\nv=2\r\n')#m=7随机闪烁
        while not self.is_levitating and (time.time() - start) < duration and self.state == 'guiding_mode1':
            time.sleep(0.5)
        self.ble.shake_sync(0)
        self._mark_interaction()

        # Only transition if we are still in the correct state
        if self.state == 'guiding_mode1':
            if not self.is_levitating:
                self.enter_idle()
            else:
                self.guide_finished()

    def mode2(self):
        print('mode2')
        # self.ble.message_sync('s=0')  # 进入非省电状态
        # time.sleep(0.5)
        duration = 8.0
        start = time.time()
        # self.ble.mode_sync(2)  # blue-purple slow flow
        # time.sleep(0.5)
        # self.ble.shake_sync(1)
        self.ble.message_sync('s=0\r\nm=2\r\nv=1\r\n')#TODO v=1待修改-提供指令-周工
        while not self.is_levitating and (time.time() - start) < duration and self.state == 'guiding_mode2':
            time.sleep(0.5)
        self.ble.shake_sync(0)
        self._mark_interaction()

        # Only transition if we are still in the correct state
        if self.state == 'guiding_mode2':
            if not self.is_levitating:
                self.enter_idle()
            else:
                self.guide_finished()

    def fatigue_breath_guide(self):
        print('start breath guide')
        time.sleep(0.2)
        # self.ble.message_sync('s=0')
        # time.sleep(0.5)
        # self.ble.mode_sync(1)
        # time.sleep(0.5)
        # self.ble.shake_sync(4)
        self.ble.message_sync('s=0\r\nm=1\r\nv=5\r\n')
        self.music(
            'music/breath3.WAV',
            max_duration=180,
            loops=5,
            tick_callback=self.print_current_emotion,
            tick_interval=5.0,
        )
        print("breath guide finished")
        # self.ble.mode_sync(3)
        # time.sleep(0.5)
        self.ble.shake_sync(0)
        time.sleep(0.5)
        # 仅 standby 会进入省电状态

        if self.state == 'guiding_fatigue':
            self.guide_finished()

    def print_current_emotion(self, required_rr_count=60):
        rr_snapshot = list(self.ble.rri)
        if len(rr_snapshot) < required_rr_count:
            print(f"[emotion] RR not enough: {len(rr_snapshot)}/{required_rr_count}")
            return None

        if self.emotion_classifier is None:
            self.emotion_classifier = RKNNEmotionClassifier()

        result = self.emotion_classifier.infer_from_rr_intervals(
            rr_snapshot,
            required_rr_count=required_rr_count,
        )
        emotion = int(result['pred_idx'])
        print(f"[emotion] {emotion}")
        return emotion

    def stop_music(self,):
        pygame.mixer.music.stop() # 停止音乐

    def stop_interaction(self,):
        time.sleep(1)
        self.stop_music()
        self.ble.mode_sync(3)#关灯
        time.sleep(0.5)
        self.ble.shake_sync(0)#关震动
        time.sleep(0.5)
        self.ble.jump_sync(0)#关跳动
        time.sleep(0.5)
        self.ble.message_sync('s=1')  # 进入省电状态

    def music(self, sound_file, interrupt=True, max_duration=None, loops=0, tick_callback=None, tick_interval=None):
        """播放音频文件并等待播放完成

        Args:
            sound_file: 音频文件路径
            max_duration: 最大播放时长（秒），None表示播放完整音频
            loops: 循环播放次数，0表示播放1次，1表示播放2次（原始+重复1次），以此类推
            tick_callback: 播放期间定时执行的回调
            tick_interval: 回调执行间隔（秒）
        """
        if not os.path.isabs(sound_file):
            sound_file = os.path.join(APP_DIR, sound_file)
        pygame.mixer.music.load(sound_file)
        pygame.mixer.music.play(loops=loops)

        start_time = time.time()
        last_tick_time = start_time
        # 等待音频播放完成，同时检查is_here状态和播放时长
        while pygame.mixer.music.get_busy():
            if interrupt and self.is_levitating:
                print("dot put on the base, stopping music")
                pygame.mixer.music.stop()
                break
            elif max_duration and (time.time() - start_time >= max_duration):
                print(f"Reached max duration {max_duration}s, stopping music")
                pygame.mixer.music.stop()
                break
            elif tick_callback and tick_interval and (time.time() - last_tick_time >= tick_interval):
                tick_callback()
                last_tick_time = time.time()
            # self.ble.message_sync('E=1')
            time.sleep(0.1)

    def wait_to_accumulate(self,):
        self.ble.mode_sync(6)
        self.le = False
        self.is_levitating = False
        self.music('music/start.WAV', max_duration=10)
        self.le = True
        self.ble.mode_sync(3)

    def _enter_standby(self, event=None):
        print('enter standby')
        threading.Thread(target=self._standby_loop, daemon=True).start()

    def _standby_loop(self):
        self.stop_interaction()  # 已包含 s=1 省电状态
        self.hall.write_string('platform_down')
        time.sleep(5)
        while self.state == 'standby':
            if not self.is_levitating:
                while not self.ble.is_connected:
                    time.sleep(0.5)
                self.ble.message_sync('s=0')  # 退出待机时进入非省电状态
                print('standby_done')
                time.sleep(0.5)  # 给一个短暂的过渡时间，确保 standby 完全结束后再进入下一个状态
                self.standby_done()
                return
            time.sleep(0.5)

    def _enter_baseline(self, event=None):
        time.sleep(3)
        self.hall.write_string('platform_down')
        time.sleep(5)
        self.wait_to_accumulate()
        # self.hall.write_string('coil_flag=1')
        # self.hall.write_string('platform_up')
        # time.sleep(5)
        self.ble.color_sync(100, 100, 100)
        self.baseline_done()

    def _enter_waiting(self, event=None):
        threading.Thread(target=self._waiting_loop, daemon=True).start()

    def _waiting_loop(self):
        self.waiting_to_start()
        if self.is_here:
            self.person_detected()

    def _enter_engaged(self, event=None):
        threading.Thread(target=self._engaged_loop, daemon=True).start()

    def _engaged_loop(self):
        print('usr engaged')
        start = time.time()
        self._mark_interaction()
        self.ble.color_sync(78, 58, 158)
        time.sleep(0.5)
        self.ble.message_sync('s=0')
        while self.state == 'engaged':

            if not self.is_levitating:
                print('start mode monitoring')
                time.sleep(6)#sleep 30
                if self.state != 'engaged':
                    return
                # if self.fsm.ppg_device.heartrate != 0:
                #     self.need_fatigue()
                #     return
                self._mark_interaction()
                # if not self.is_levitating:
                #     self.ble.mode_sync(2)
                #     time.sleep(0.5)
                while self.state == 'engaged' and not self.is_levitating:
                    # print('start inspiration monitoring')
                    if len(self.ble.gyroscope) < 3:
                        time.sleep(0.5)
                        continue

                    last_five = [self.ble.gyroscope[-1], self.ble.gyroscope[-2],
                                 self.ble.gyroscope[-3]]

                    if set(last_five) == {1}:
                        self.need_mode1()
                        return
                    elif set(last_five) == {2}:
                        self.need_mode2()
                        return
                    elif set(last_five) == {3}:
                        self.need_mode3()
                        return
                    elif set(last_five) == {0}:
                        idle_elapsed = time.time() - self.last_interaction_ts
                        print(f'idle elapsed: {idle_elapsed}s')
                        if idle_elapsed > 10: #and not self.idle_mode_running:
                            self.enter_idle()
                            return
                        if idle_elapsed <= 10:
                            time.sleep(1)
                            continue
                    else:
                        time.sleep(0.5)
                # self.ble.color_sync(78, 58, 158)
            # if time.time() - start > 30:
            #     print('usr works too much time')
            #     self.enter_breathing_444()
            #     return
            if not self.is_here:
                self.lost_person()
                return
            time.sleep(1)

    def _desk_idle_mode(self):
        print('enter desk idle mode')
        if self.idle_mode_running:
            return
        if self.state != 'desk_idle':
            return
        self.idle_mode_running = True
        self.ble.message_sync('s=0')  # 进入非省电状态
        time.sleep(0.5)
        self.ble.color_sync(200, 220, 255)  # soft white steady
        idle_start = time.time()
        while self.state == 'desk_idle' and (time.time() - idle_start) < 300:
            if self.is_levitating:
                self.idle_mode_running = False
                if self.state == 'desk_idle':
                    self.idle_waiting()
                return
            # gentle pulse every 30s 振动一下 多个指令合并触发效果
            #TODO 待修改-60s振动一下（非底座待机模式）
            self.ble.shake_sync(6)# v=3 -> v=6
            time.sleep(0.5)
            self.ble.shake_sync(0)
            for _ in range(30):
                if self.is_levitating:
                    self.idle_mode_running = False
                    if self.state == 'desk_idle':
                        self.idle_waiting()
                    return
                if self.state != 'desk_idle':
                    self.idle_mode_running = False
                    return
                if len(self.ble.gyroscope) < 3:
                    time.sleep(0.5)
                    continue

                last_five = [self.ble.gyroscope[-1], self.ble.gyroscope[-2],
                             self.ble.gyroscope[-3]]

                if set(last_five) == {1}:
                    self.need_mode1()
                    self.idle_mode_running = False
                    return
                elif set(last_five) == {2}:
                    self.need_mode2()
                    self.idle_mode_running = False
                    return
                elif set(last_five) == {3}:
                    self.need_mode3()
                    self.idle_mode_running = False
                    return
                elif set(last_five) == {0}:
                    pass
                time.sleep(1)
        # after 5 minutes of stillness, enter standby where outputs are stopped
        self.idle_mode_running = False
        self._mark_interaction()
        if self.state == 'desk_idle':
            self.idle_done() #5分钟后进入待机模式

    def _enter_desk_idle_mode(self, event=None):
        threading.Thread(target=self._desk_idle_mode, daemon=True).start()

    def mode3(self):
        print('mode3: intense shake response')
        # self.ble.message_sync('s=0')  # 进入非省电状态
        # time.sleep(0.5)
        duration = 10.0
        start = time.time()
        # self.ble.mode_sync(4)  # orange fast flow
        # time.sleep(0.5)
        # self.ble.shake_sync(3)
        self.ble.message_sync("s=0\r\nm=4\r\nv=3\r\n")
        while not self.is_levitating and (time.time() - start) < duration and self.state == 'guiding_mode3':
            time.sleep(0.25)
        self.ble.shake_sync(0)
        self._mark_interaction()

        if self.state == 'guiding_mode3':
            if not self.is_levitating:
                self.enter_idle()
            else:
                self.guide_finished()

    def _enter_guiding_fatigue(self, event=None):
        threading.Thread(target=self.fatigue_breath_guide, daemon=True).start()

    def _enter_guiding_mode1(self, event=None):
        print('usr take the dot (mode1 )')
        threading.Thread(target=self.mode1, daemon=True).start()

    def _enter_guiding_mode2(self, event=None):
        threading.Thread(target=self.mode2, daemon=True).start()

    def _enter_guiding_mode3(self, event=None):
        threading.Thread(target=self.mode3, daemon=True).start()

    def _enter_breathing_444(self, event=None):
        """进入444呼吸模式（由前端双击情绪球触发）"""
        print('[444呼吸模式] Entering breathing 444 mode from web interface')
        threading.Thread(target=self._breathing_444_loop, daemon=True).start()

    def _breathing_444_loop(self):
        """444呼吸模式的主循环"""
        print('[444呼吸模式] Breathing 444 mode started')

        time.sleep(0.5)
        # self.ble.message_sync('s=0')  # 进入非省电状态
        # time.sleep(0.5)
        # self.ble.message_sync('m=1')
        # 合并指令
        self.hall.write_string('platform_breath_open')

        time.sleep(4)
        self.ble.message_sync('s=0\r\nm=1\r\n')
        # TODO: 在这里添加444呼吸模式的具体行为
        
        time.sleep(60)
        self.hall.write_string('platform_breath_close')
        self.ble.message_sync('m=3')
        # self.hall.write_string('platform_up')
        # 444呼吸模式完成后，返回 engaged 状态
        if self.state == 'breathing_444':
            print('[444呼吸模式] Breathing 444 mode finished, returning to engaged')
            self.breathing_444_done()

    def _handle_breathing_444_command(self, command):
        """处理来自前端的444呼吸模式命令"""
        print(f'[444呼吸模式] Received command: {command}')
        if command == 'enter_special_mode':
            # 只有在 engaged 状态才能进入444呼吸模式
            if self.state == 'engaged':
                self.enter_breathing_444()
            elif command == 'other':
                print(1)
                #TODO 检测电量或者其他
            else:
                print(f'[444呼吸模式] Cannot enter breathing 444 mode from state: {self.state}, must be in engaged state')

    def _monitor_breathing_444_commands(self):
        """轮询检查是否有待处理的444呼吸模式命令"""
        print('[444呼吸模式] Starting command monitor')
        while True:
            try:
                if self.fsm.visualizer and hasattr(self.fsm.visualizer, 'pending_special_mode_command'):
                    command = self.fsm.visualizer.pending_special_mode_command
                    if command:
                        # 清除待处理命令
                        self.fsm.visualizer.pending_special_mode_command = None
                        # 处理命令
                        self._handle_breathing_444_command(command)
            except Exception as e:
                print(f'[444呼吸模式] Error in command monitor: {e}')
            time.sleep(0.5)

    def main(self,):
        self.start_services()
        self.start()
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            self.fsm.stop()


def main():
    Fatigue = dot(data_source = 'ppg')
    Fatigue.main()

if __name__ == "__main__":
    setup_logging()  # 将 stdout/stderr 同时写入 demo.log，便于后续查找报错
    # os.system('sudo systemctl restart bluetooth')
    main()
