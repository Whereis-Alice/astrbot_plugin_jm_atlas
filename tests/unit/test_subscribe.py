"""订阅通知与章节下载进度。"""

import sqlite3

from core.subscribe import SubscriptionManager


def test_notification_preserves_download_cursor(data_dir):
    manager = SubscriptionManager(data_dir / "subscriptions.db")
    key = ("qq:GroupMessage:123", "123456")
    assert manager.add(*key, "user", "漫画", 3)

    manager.mark_notified(*key, 5)
    assert manager.get_last_count(*key) == 3
    assert manager.list_all()[0]["notified_count"] == 5

    manager.update_count(*key, 4)
    assert manager.get_last_count(*key) == 4
    assert manager.list_all()[0]["notified_count"] == 5

    manager.update_count(*key, 6)
    assert manager.get_last_count(*key) == 6
    assert manager.list_all()[0]["notified_count"] == 6


def test_migrate_existing_subscription(data_dir):
    db_path = data_dir / "legacy.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("""
            CREATE TABLE subscriptions (
                umo TEXT NOT NULL, album_id TEXT NOT NULL,
                user_id TEXT, title TEXT, last_count INTEGER DEFAULT 0,
                PRIMARY KEY (umo, album_id)
            )
        """)
        conn.execute(
            "INSERT INTO subscriptions VALUES (?, ?, ?, ?, ?)",
            ("qq:FriendMessage:123", "123456", "user", "漫画", 4),
        )

    manager = SubscriptionManager(db_path)
    assert manager.get_last_count("qq:FriendMessage:123", "123456") == 4
    assert manager.list_all()[0]["notified_count"] == 4
