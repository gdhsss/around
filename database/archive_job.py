from __future__ import annotations

import csv
import os
import time
from datetime import datetime, timedelta

try:
    # 当以包方式导入（如 demo.py: from database.archive_job import ...）
    from .connection_pool import ConnectionPool
    from .db_manager import DBManager
    from .main import get_device_key
    from .sqlite_utils import SQLiteHelper
except ImportError:  # 允许直接运行该文件
    from connection_pool import ConnectionPool
    from db_manager import DBManager
    from main import get_device_key
    from sqlite_utils import SQLiteHelper


def _get_db_path() -> str:
    """获取 SQLite 加密库路径（与线上使用的同一文件）。"""
    # 与 demo 中的 ayuan_data.db 放在项目根目录
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_dir, "ayuan_data.db")


def _ensure_archive_dir() -> str:
    """确保归档目录存在，返回路径。"""
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    archive_dir = os.path.join(base_dir, "archive")
    os.makedirs(archive_dir, exist_ok=True)
    return archive_dir


def _date_range_for_day(day: datetime) -> tuple[int, int]:
    """
    根据日期生成该日 00:00:00 和 23:59:59 对应的整型时间范围（yyyyMMddHHmmss）。
    """
    start = int(day.strftime("%Y%m%d") + "000000")
    end = int(day.strftime("%Y%m%d") + "235959")
    return start, end


def _cleanup_old_csv(archive_dir: str, keep_days: int = 10) -> None:
    """
    清理归档目录中早于 keep_days 的 CSV 备份文件，只保留最近 keep_days 天。

    仅针对以下命名格式的文件：
      - device_ppg_data_YYYYMMDD.csv
      - device_mic_radar_data_YYYYMMDD.csv
    其它文件（例如 vacuum_duration.log）不会删除。
    """
    cutoff_day = datetime.now() - timedelta(days=keep_days)
    cutoff_str = cutoff_day.strftime("%Y%m%d")

    for name in os.listdir(archive_dir):
        if not name.endswith(".csv"):
            continue
        if not (name.startswith("device_ppg_data_") or name.startswith("device_mic_radar_data_")):
            continue
        # 提取文件名中的日期部分
        parts = name.rsplit("_", 1)
        if len(parts) != 2:
            continue
        date_part = parts[1].replace(".csv", "")
        if len(date_part) != 8 or not date_part.isdigit():
            continue

        # 早于保留窗口的日期将被删除
        if date_part < cutoff_str:
            full_path = os.path.join(archive_dir, name)
            try:
                os.remove(full_path)
                print(f"[archive_job] 已删除过期归档文件: {full_path}")
            except Exception as e:
                print(f"[archive_job] 删除过期归档文件失败 {full_path}: {e}")


def archive_previous_day(target_day: datetime | None = None) -> None:
    """
    将前一天（或指定日期）的数据从两张表归档到 CSV，并删除表中对应历史数据，最后压缩 SQLite 库。

    表：
      - device_ppg_data(hr, blood_oxygen, time)
      - device_mic_radar_data(hr, time)
    """
    # 1. 计算目标日期（默认昨天）
    if target_day is None:
        day = datetime.now() - timedelta(days=1)
    else:
        day = target_day

    day_str = day.strftime("%Y%m%d")
    start_ts, end_ts = _date_range_for_day(day)

    print(f"[archive_job] 归档日期: {day_str}, 范围: {start_ts} - {end_ts}")

    # 2. 初始化数据库工具
    db_path = _get_db_path()
    db_key = get_device_key()
    manager = DBManager(db_path, db_key)
    pool = ConnectionPool(manager)
    helper = SQLiteHelper(pool)

    archive_dir = _ensure_archive_dir()

    # 3. 归档 device_ppg_data
    ppg_rows = helper.fetch_all(
        """
        SELECT hr, blood_oxygen, time
        FROM device_ppg_data
        WHERE time BETWEEN ? AND ?
        """,
        (start_ts, end_ts),
    )
    if ppg_rows:
        ppg_csv_path = os.path.join(archive_dir, f"device_ppg_data_{day_str}.csv")
        with open(ppg_csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["hr", "blood_oxygen", "time"])
            for row in ppg_rows:
                writer.writerow([row["hr"], row["blood_oxygen"], row["time"]])
        print(f"[archive_job] 已导出 {len(ppg_rows)} 条 PPG 数据到 {ppg_csv_path}")

        # 删除已归档数据
        helper.execute(
            "DELETE FROM device_ppg_data WHERE time BETWEEN ? AND ?",
            (start_ts, end_ts),
        )
        print(f"[archive_job] 已删除 device_ppg_data 中对应历史数据")
    else:
        print("[archive_job] 指定日期 PPG 无数据，无需归档")

    # 4. 归档 device_mic_radar_data
    mic_rows = helper.fetch_all(
        """
        SELECT hr, time
        FROM device_mic_radar_data
        WHERE time BETWEEN ? AND ?
        """,
        (start_ts, end_ts),
    )
    if mic_rows:
        mic_csv_path = os.path.join(archive_dir, f"device_mic_radar_data_{day_str}.csv")
        with open(mic_csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["hr", "time"])
            for row in mic_rows:
                writer.writerow([row["hr"], row["time"]])
        print(f"[archive_job] 已导出 {len(mic_rows)} 条 MicRadar HR 数据到 {mic_csv_path}")

        # 删除已归档数据
        helper.execute(
            "DELETE FROM device_mic_radar_data WHERE time BETWEEN ? AND ?",
            (start_ts, end_ts),
        )
        print(f"[archive_job] 已删除 device_mic_radar_data 中对应历史数据")
    else:
        print("[archive_job] 指定日期 MicRadar 无数据，无需归档")

    # 5. 清理过期 CSV，只保留最近 keep_days 天
    _cleanup_old_csv(archive_dir, keep_days=10)

    # 6. 压缩（VACUUM）整个 SQLite 库，并记录压缩时长
    print("[archive_job] 开始执行 VACUUM 压缩数据库")
    t0 = time.perf_counter()
    helper.execute("VACUUM;", commit=True)
    vacuum_elapsed = time.perf_counter() - t0
    print(f"[archive_job] VACUUM 完成，耗时: {vacuum_elapsed:.2f} 秒")
    # 将压缩时长写入归档目录下的日志，便于后续统计
    vacuum_log_path = os.path.join(archive_dir, "vacuum_duration.log")
    with open(vacuum_log_path, "a", encoding="utf-8") as f:
        f.write(f"{datetime.now().isoformat()}\t{vacuum_elapsed:.2f}\t秒\n")
    print("[archive_job] 归档任务结束")


if __name__ == "__main__":
    # 直接运行本脚本时，归档“前一天”的数据
    archive_previous_day()
