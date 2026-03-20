# -*- coding: utf-8 -*-
"""PPG 数据保存：仅持久化当前最新一条 (hr, blood_oxygen)，写入 device_ppg_data，无队列。"""
from datetime import datetime
import logging
import os


def _get_logger() -> logging.Logger:
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    log_path = os.path.join(base_dir, "demo.log")

    logger = logging.getLogger("PPGDataSaver")
    logger.setLevel(logging.INFO)

    if not logger.handlers:
        formatter = logging.Formatter(
            fmt="%(asctime)s %(levelname)s [%(name)s] [%(threadName)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        file_handler = logging.FileHandler(log_path, mode="a", encoding="utf-8")
        file_handler.setFormatter(formatter)

        logger.addHandler(stream_handler)
        logger.addHandler(file_handler)
        logger.propagate = False

    return logger


logger = _get_logger()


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
            logger.exception("PPGDataSaver 写入失败: %s", e)

    def saveMicRadar(self, hr):
        """保存当前最新一条 MicRadar 心率（覆盖 id=1 行）。"""
        try:
            t = datetime.now().strftime("%Y%m%d%H%M%S")
            self._helper.execute(self._mic_radar_sql, (str(hr), int(t)))
        except Exception as e:
            logger.exception("MicRadarDataSaver 写入失败: %s", e)


__all__ = ["PPGDataSaver"]
