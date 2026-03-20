from contextlib import contextmanager
from typing import Any, Iterable, List, Mapping, Optional, Sequence, Union

try:
    # 当以包方式导入（如 demo.py: from database.sqlite_utils import ...）
    from .db_manager import DBManager
except ImportError:  # 允许直接运行该文件
    from db_manager import DBManager


SqlParams = Union[Sequence[Any], Mapping[str, Any], None]


class SQLiteHelper:
    """
    通用 SQLite 操作工具类，基于已加密的 DBManager 封装。

    - 统一 get_connection / close_connection
    - 简化常见的增删改查
    - 提供事务上下文管理
    """

    def __init__(self, db_manager: DBManager) -> None:
        self._db = db_manager

    # -------- 基础执行接口 --------
    def execute(
        self,
        sql: str,
        params: SqlParams = None,
        commit: bool = True,
    ) -> int:
        """
        执行 INSERT/UPDATE/DELETE 等写操作，返回影响行数。
        """
        conn = self._db.get_connection()
        try:
            cursor = conn.execute(sql, params or [])
            if commit:
                conn.commit()
            return cursor.rowcount
        finally:
            self._db.close_connection(conn)

    def executemany(
        self,
        sql: str,
        seq_of_params: Iterable[SqlParams],
        commit: bool = True,
    ) -> int:
        """
        批量执行写操作，返回总影响行数。
        """
        conn = self._db.get_connection()
        try:
            cursor = conn.executemany(sql, seq_of_params)
            if commit:
                conn.commit()
            return cursor.rowcount
        finally:
            self._db.close_connection(conn)

    # -------- 查询接口 --------
    def fetch_one(
        self,
        sql: str,
        params: SqlParams = None,
    ) -> Optional[dict]:
        """
        查询单条记录，返回字典或 None。
        """
        conn = self._db.get_connection()
        try:
            cursor = conn.execute(sql, params or [])
            row = cursor.fetchone()
            return dict(row) if row is not None else None
        finally:
            self._db.close_connection(conn)

    def fetch_all(
        self,
        sql: str,
        params: SqlParams = None,
    ) -> List[dict]:
        """
        查询多条记录，返回字典列表。
        """
        conn = self._db.get_connection()
        try:
            cursor = conn.execute(sql, params or [])
            return [dict(row) for row in cursor.fetchall()]
        finally:
            self._db.close_connection(conn)

    # -------- 事务支持 --------
    @contextmanager
    def transaction(self):
        """
        简单事务上下文管理：

        with helper.transaction() as conn:
            conn.execute(...)
            conn.execute(...)
        """
        conn = self._db.get_connection()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            self._db.close_connection(conn)


__all__ = ["SQLiteHelper"]

