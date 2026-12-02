
import sqlite3
from pathlib import Path

# app.pyと同じ場所にあるデータベースを使用
DATABASE = Path(__file__).resolve().parent / "database.db"


def insert_test_data():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")

    try:
        # =========================
        # 1. 既存の商店街・店舗データを削除
        # =========================
        # ユーザー、ジャンル、タグのマスターデータは残す

        conn.execute("DELETE FROM store_tags")
        conn.execute("DELETE FROM stores")
        conn.execute("DELETE FROM shopping_streets")

        # =========================
        # 2. ジャンル登録
        # =========================

        category_names = ["カフェ", "飲食", "雑貨"]

        for name in category_names:
            conn.execute("""
                INSERT OR IGNORE INTO categories (category_name)
                VALUES (?)
            """, (name,))

        categories = {
            row["category_name"]: row["category_id"]
            for row in conn.execute("""
                SELECT category_id, category_name
                FROM categories
            """).fetchall()
        }

        # =========================
        # 3. タグ登録
        # =========================

        tag_names = ["テイクアウト", "レトロ"]

        for name in tag_names:
            conn.execute("""
                INSERT OR IGNORE INTO tags (tag_name)
                VALUES (?)
            """, (name,))

        tags = {
            row["tag_name"]: row["tag_id"]
            for row in conn.execute("""
                SELECT tag_id, tag_name
                FROM tags
            """).fetchall()
        }

        # =========================
        # 4. 実在する商店街をベースに登録
        # =========================
        # 緯度・経度は地図表示テスト用の仮の代表地点

        streets_data = [
            (
                "大宮南銀座商店会",
                "埼玉県さいたま市大宮区仲町1丁目",
                "大宮駅東口側にある商店会。周辺の店舗を紹介するためのテストデータです。",
                35.9058,
                139.6275
            ),
            (
                "なかまち商店街",
                "埼玉県さいたま市浦和区仲町1丁目",
                "仲一街商店会をベースにしたテスト用商店街です。",
                35.8608,
                139.6546
            ),
            (
                "北浦和西口銀座商店街",
                "埼玉県さいたま市浦和区北浦和4丁目",
                "北浦和駅西口側にある商店街をベースにしたテスト用データです。",
                35.8720,
                139.6350
            )
        ]

        for name, address, description, latitude, longitude in streets_data:
            conn.execute("""
                INSERT INTO shopping_streets (
                    street_name,
                    address,
                    description,
                    latitude,
                    longitude
                )
                VALUES (?, ?, ?, ?, ?)
            """, (
                name,
                address,
                description,
                latitude,
                longitude
            ))

        streets = {
            row["street_name"]: row["street_id"]
            for row in conn.execute("""
                SELECT street_id, street_name
                FROM shopping_streets
            """).fetchall()
        }

        # =========================
        # 5. 店舗登録（検索テスト用）
        # =========================
        # 店舗名・説明は実在店舗の情報ではなく、テスト用

        stores_data = [
            ("大宮南銀座商店会", "Aカフェ", "カフェ", ["テイクアウト"]),
            ("大宮南銀座商店会", "Bカフェ", "カフェ", ["レトロ"]),
            ("大宮南銀座商店会", "C雑貨店", "雑貨", ["レトロ"]),

            ("なかまち商店街", "D食堂", "飲食", ["テイクアウト"]),
            ("なかまち商店街", "Eレストラン", "飲食", ["テイクアウト"]),
            ("なかまち商店街", "F雑貨店", "雑貨", ["レトロ"]),

            ("北浦和西口銀座商店街", "Gカフェ", "カフェ", ["レトロ"]),
            ("北浦和西口銀座商店街", "H雑貨店", "雑貨", ["テイクアウト"]),
            ("北浦和西口銀座商店街", "I雑貨店", "雑貨", ["レトロ"])
        ]

        for street_name, store_name, category_name, tag_list in stores_data:

            cursor = conn.execute("""
                INSERT INTO stores (
                    street_id,
                    category_id,
                    store_name
                )
                VALUES (?, ?, ?)
            """, (
                streets[street_name],
                categories[category_name],
                store_name
            ))

            store_id = cursor.lastrowid

            for tag_name in tag_list:
                conn.execute("""
                    INSERT INTO store_tags (
                        store_id,
                        tag_id
                    )
                    VALUES (?, ?)
                """, (store_id, tags[tag_name]))

        conn.commit()

        print("テストデータの登録が完了しました！")
        print("商店街：3件")
        print("店舗：9件")
        print("ジャンル：3種類")
        print("タグ：2種類")

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


if __name__ == "__main__":
    insert_test_data()
