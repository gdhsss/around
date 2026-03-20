import sqlite3


# Deleted:from pysqlcipher3 import dbapi2 as sqlite3

class DBManager:
    def __init__(self, db_path, password):
        self.db_path = db_path
        self.password = password

    def get_connection(self):
        """获取数据库连接"""
        # 允许连接被不同线程使用：BLE/通知回调可能在子线程触发写入。
        # 配合 SQLiteHelper/ConnectionPool 的“取出->使用->关闭/归还”流程避免并发同连接。
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def close_connection(self, conn):
        if conn:
            conn.close()