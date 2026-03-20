from queue import Empty, Full, Queue
from threading import Lock

try:
    # 当以包方式导入（如 demo.py: from database.connection_pool import ...）
    from .db_manager import DBManager
except ImportError:  # 允许直接运行该文件
    from db_manager import DBManager


class ConnectionPool:
    """
    简单的 SQLite 连接池封装，复用已有的 DBManager 接口。

    - 与 DBManager 保持相同的 get_connection / close_connection 接口
    - 可以直接传给 SQLiteHelper 使用（duck typing）
    - 线程安全（内部使用 Queue + Lock）

    注意：
    - 默认最大连接数较小，避免在资源有限的设备上开太多连接
    - 如果在多线程环境下共用连接，请确保 SQLite 编译为线程安全模式
    """

    def __init__(self, db_manager: DBManager, max_size: int = 20) -> None:
        self._db = db_manager
        # 注意：这里保留 max_size 参数以兼容旧构造函数，但为了彻底避免 SQLite
        # “跨线程使用同一连接对象”的问题，我们不再复用连接。
        self._pool: "Queue[object]" = Queue(maxsize=max_size)
        self._lock = Lock()

    def get_connection(self):
        """
        每次返回新连接，避免连接对象在不同线程间被复用。
        """
        return self._db.get_connection()

    def close_connection(self, conn) -> None:
        """
        关闭连接，不做池化复用，避免跨线程 SQLite 约束触发。
        """
        if conn is None:
            return
        self._db.close_connection(conn)


__all__ = ["ConnectionPool"]

