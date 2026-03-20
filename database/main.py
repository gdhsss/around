import os
import time
try:
    # 当以包方式导入（如 demo.py: from database.main import ...）
    from .db_manager import DBManager
    from .schema import init_tables
    from .repo import AyuanRepo
    from .sqlite_utils import SQLiteHelper
    from .connection_pool import ConnectionPool
except ImportError:  # 允许直接运行该文件
    from db_manager import DBManager
    from schema import init_tables
    from repo import AyuanRepo
    from sqlite_utils import SQLiteHelper
    from connection_pool import ConnectionPool

# 建议方案：从环境变量获取密钥，或者读取 /etc/machine-id (Linux 唯一设备码)
# 这样每台设备的数据库密码都不一样，拔出 SD 卡换个机器就打不开
def get_device_key():
    # 这是一个示例，实际可以使用更复杂的派生算法
    # 尝试获取 Linux 的 machine-id 作为基础密钥
    try:
        with open("/etc/machine-id", "r") as f:
            return f.read().strip()
    except:
        return "default_dev_key_fallback" 

def main():
    # 1. 配置
    DB_PATH = "ayuan_data.db"
    # 使用设备 ID 作为加密密钥
    DB_KEY = get_device_key() 
    
    print(f"正在初始化加密数据库，使用密钥: {DB_KEY[:5]}***")

    # 2. 初始化（底层 DBManager + 连接池）
    manager = DBManager(DB_PATH, DB_KEY)
    pool_manager = ConnectionPool(manager)
    
    # 首次运行时建表（直接用底层 manager 建表一次即可）
    conn = manager.get_connection()
    init_tables(conn)
    manager.close_connection(conn)

    # 3. 业务操作演示（基于仓储封装，使用连接池管理）
    repo = AyuanRepo(pool_manager)

    # [cite_start]模拟：用户刚做完一次呼吸训练，得分 93 [cite: 265]
    repo.add_breathing_log(duration=108, score=93, details={"hrv": 55})

    # [cite_start]模拟：App 检测到用户当前很放松 (Calm) [cite: 131]
    repo.record_emotion("Calm")

    # 读取数据验证
    logs = repo.get_recent_logs()
    for log in logs:
        print(f"读取到记录: 时间={log['timestamp']}, 分数={log['score']}")


def main_sqlite_helper_demo():
    """
    使用 SQLiteHelper 进行增删改查的简单测试用例：
    - INSERT 一条情绪记录
    - SELECT 查询刚刚插入的记录
    - UPDATE 修改该记录
    - DELETE 逻辑删除（标记 is_deleted=1）
    """
    DB_PATH = "around_local.db"
    DB_KEY = get_device_key()

    print(f"[SQLiteHelper] 使用密钥初始化: {DB_KEY[:5]}***")

    manager = DBManager(DB_PATH, DB_KEY)
    pool_manager = ConnectionPool(manager)

    # 确保表结构存在（依旧用底层 manager 建表）
    conn = manager.get_connection()
    init_tables(conn)
    manager.close_connection(conn)

    # SQLiteHelper 使用连接池版本的 manager
    helper = SQLiteHelper(pool_manager)

    # 1. 插入一条情绪历史
    import uuid
    test_id = str(uuid.uuid4())
    ts = int(time.time())
    print(f"[SQLiteHelper] 插入测试 emotion_history, uuid={test_id}")

    insert_sql = """
    INSERT INTO emotion_history (uuid, timestamp, emotion_type, level, is_deleted)
    VALUES (?, ?, ?, ?, 0)
    """
    helper.execute(insert_sql, (test_id, ts, "Calm", 5))

    # 2. 查询刚刚插入的记录
    print("[SQLiteHelper] 查询刚插入的记录")
    row = helper.fetch_one(
        "SELECT * FROM emotion_history WHERE uuid = ?",
        (test_id,),
    )
    print("查询结果:", row)

    # 3. 更新该记录 level 字段
    print("[SQLiteHelper] 更新该记录 level=10")
    update_sql = "UPDATE emotion_history SET level = ? WHERE uuid = ?"
    helper.execute(update_sql, (10, test_id))

    row_after_update = helper.fetch_one(
        "SELECT * FROM emotion_history WHERE uuid = ?",
        (test_id,),
    )
    print("更新后记录:", row_after_update)

    # 4. 逻辑删除（将 is_deleted 置为 1）
    print("[SQLiteHelper] 逻辑删除该记录 (is_deleted=1)")
    delete_sql = "UPDATE emotion_history SET is_deleted = 1 WHERE uuid = ?"
    helper.execute(delete_sql, (test_id,))

    row_after_delete = helper.fetch_one(
        "SELECT * FROM emotion_history WHERE uuid = ?",
        (test_id,),
    )
    print("逻辑删除后记录:", row_after_delete)

if __name__ == "__main__":
    # 原有仓储示例
    # main()
    # 新增 SQLiteHelper CRUD 测试
    main_sqlite_helper_demo()