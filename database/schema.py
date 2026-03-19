def init_tables(conn):
    cursor = conn.cursor()
    
    # 启用外键支持
    cursor.execute("PRAGMA foreign_keys = ON;")

    # [cite_start]1. 用户信息表 (参考 PRD [cite: 241-246])
    # 包含头像、用户名、心情内容
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS user_profile (
        uuid TEXT PRIMARY KEY,
        username TEXT,
        mood_content TEXT,
        avatar_path TEXT,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    """)

    # [cite_start]2. 呼吸训练日志表 (参考 PRD [cite: 261-265])
    # 字段：训练时间、时长、分数
    # 增加 is_deleted 用于未来同步
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS breathing_logs (
        uuid TEXT PRIMARY KEY,
        timestamp INTEGER,  -- 存储 Unix 时间戳
        duration_sec INTEGER, -- 训练时长 (秒)
        score INTEGER,        -- 训练分数 0-100
        detail_json TEXT,     -- 预留存详细指标 (JSON格式)
        is_deleted INTEGER DEFAULT 0,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    """)

    # [cite_start]3. 情绪历史表 (参考 PRD [cite: 130-135])
    # 字段：Calm, Stress, Meditation, Entertainment 等
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS emotion_history (
        uuid TEXT PRIMARY KEY,
        timestamp INTEGER,
        emotion_type TEXT,  -- 'Calm', 'Stress', etc.
        level INTEGER DEFAULT 0,
        is_deleted INTEGER DEFAULT 0,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    """)

    # 4. 设备 PPG 数据表（心率、血氧，时间格式 yyyyMMddHHmmss 存为 14 位整数）
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS device_ppg_data (
        id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
        hr TEXT,
        blood_oxygen TEXT,
        time INTEGER
    );
    """)

    # 5. 设备 MicRadar 心率表（仅保存当前最新一条，time 格式 yyyyMMddHHmmss）
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS device_mic_radar_data (
        id INTEGER NOT NULL PRIMARY KEY,
        hr TEXT,
        time INTEGER
    );
    """)

    conn.commit()