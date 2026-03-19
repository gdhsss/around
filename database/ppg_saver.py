# -*- coding: utf-8 -*-
"""PPG 数据保存：仅持久化当前最新一条 (hr, blood_oxygen)，写入 device_ppg_data，无队列。"""
from datetime import datetime


class PPGDataSaver:
    """
    仅保存当前最新一条 PPG：每次调用 save(hr, blood_oxygen) 覆盖表中 id=1 的一行。
    time 字段为整数，格式 yyyyMMddHHmmss（14 位）。
    """

    def __init__(self, db_helper):
        """
        Args:
            db_helper: 具有 execute(sql, params) 的助手，如 SQLiteHelper 实例。
        """
        self._helper = db_helper
        self._ppg_sql = (
            "INSERT INTO device_ppg_data (hr, blood_oxygen, time) VALUES ( ?, ?, ?)"
        )

        self._mic_radar_sql = (
            "INSERT INTO device_mic_radar_data (hr, time) VALUES (?, ?)"
        )

    def savePPG(self, hr, blood_oxygen):
        """保存当前最新一条 PPG（覆盖 id=1 行）。"""
        try:
            t = datetime.now().strftime("%Y%m%d%H%M%S")
            self._helper.execute(self._ppg_sql, (str(hr), str(blood_oxygen), int(t)))
        except Exception as e:
            print(f"[PPGDataSaver] 写入失败: {e}")

    def saveMicRadar(self, hr):
        """保存当前最新一条 MicRadar 心率（覆盖 id=1 行）。"""
        try:
            t = datetime.now().strftime("%Y%m%d%H%M%S")
            self._helper.execute(self._mic_radar_sql, (str(hr), int(t)))
        except Exception as e:
            print(f"[MicRadarDataSaver] 写入失败: {e}")


__all__ = ["PPGDataSaver"]
