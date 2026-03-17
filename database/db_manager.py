import sqlite3


# Deleted:from pysqlcipher3 import dbapi2 as sqlite3

class DBManager:
    def __init__(self, db_path, password):
        self.db_path = db_path
        self.password = password

    def get_connection(self):
        """获取数据库连接"""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def close_connection(self, conn):
        if conn:
            conn.close()