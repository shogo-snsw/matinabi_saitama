import os
import sqlite3
from pathlib import Path

from flask import (
    Flask, g, jsonify, render_template,
    request, redirect, url_for, flash, session
)

from werkzeug.security import (
    generate_password_hash,
    check_password_hash
)

from flask import abort

app = Flask(__name__)

# Google Maps APIキーを環境変数から取得
app.config["GOOGLE_MAPS_API_KEY"] = os.environ.get(
    "GOOGLE_MAPS_API_KEY"
)

# セッション・メッセージ用の秘密鍵
app.secret_key = "dev-only-change-this"

# データベースの保存場所
DATABASE = Path(__file__).resolve().parent / "database.db"


# データベース接続
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DATABASE)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")

    return g.db


# リクエスト終了時に接続を閉じる
@app.teardown_appcontext
def close_db(error):
    db = g.pop("db", None)

    if db is not None:
        db.close()


# 選択されたタグIDの確認
def get_valid_tag_ids(db, raw_tag_ids):
    try:
        # 数値に変換し、重複を取り除く
        tag_ids = list(dict.fromkeys(
            int(tag_id) for tag_id in raw_tag_ids
        ))
    except (ValueError, TypeError):
        return None

    # タグは最大3つ
    if len(tag_ids) > 3:
        return None

    # 選択されたタグがすべて存在するか確認
    if tag_ids:
        placeholders = ",".join("?" for _ in tag_ids)

        existing_tags = db.execute(
            f"""
            SELECT tag_id
            FROM tags
            WHERE tag_id IN ({placeholders})
            """,
            tag_ids
        ).fetchall()

        if len(existing_tags) != len(tag_ids):
            return None

    return tag_ids


# 利用者向け検索条件画面
@app.route("/")
def index():
    db = get_db()

    categories = db.execute("""
        SELECT category_id, category_name
        FROM categories
        ORDER BY category_name
    """).fetchall()

    tags = db.execute("""
        SELECT tag_id, tag_name
        FROM tags
        ORDER BY tag_name
    """).fetchall()

    return render_template(
        "search.html",
        categories=categories,
        tags=tags
    )


# 検索結果画面
@app.route("/search-results")
def search_results():
    db = get_db()

    # GETで送信されたジャンルID・タグIDを取得
    raw_category_ids = request.args.getlist("category_ids")
    raw_tag_ids = request.args.getlist("tag_ids")

    # IDを整数に変換し、重複を除去
    try:
        category_ids = list(dict.fromkeys(
            int(value) for value in raw_category_ids
        ))
        tag_ids = list(dict.fromkeys(
            int(value) for value in raw_tag_ids
        ))
    except ValueError:
        category_ids = []
        tag_ids = []

    # DBに存在するIDだけを残す
    if category_ids:
        placeholders = ",".join("?" for _ in category_ids)
        existing = db.execute(
            f"""
            SELECT category_id
            FROM categories
            WHERE category_id IN ({placeholders})
            """,
            category_ids
        ).fetchall()
        category_ids = [row["category_id"] for row in existing]

    if tag_ids:
        placeholders = ",".join("?" for _ in tag_ids)
        existing = db.execute(
            f"""
            SELECT tag_id
            FROM tags
            WHERE tag_id IN ({placeholders})
            """,
            tag_ids
        ).fetchall()
        tag_ids = [row["tag_id"] for row in existing]

    results = []

    # どちらかの条件が選択されている場合だけ検索
    if category_ids or tag_ids:

        category_condition = ""
        tag_condition = ""
        params = []

        # ジャンル一致店舗数を数える条件
        if category_ids:
            placeholders = ",".join("?" for _ in category_ids)
            category_condition = f"""
                AND stores.category_id IN ({placeholders})
            """
            params.extend(category_ids)

        # タグ一致店舗数を数える条件
        if tag_ids:
            placeholders = ",".join("?" for _ in tag_ids)
            tag_condition = f"""
                AND store_tags.tag_id IN ({placeholders})
            """
            params.extend(tag_ids)

        # 商店街ごとの一致店舗数を集計
        sql = f"""
            WITH scored AS (
                SELECT
                    shopping_streets.street_id,
                    shopping_streets.street_name,
                    shopping_streets.address,
                    shopping_streets.description,
                    shopping_streets.latitude,
                    shopping_streets.longitude,

                    (
                        SELECT COUNT(DISTINCT stores.store_id)
                        FROM stores
                        WHERE stores.street_id = shopping_streets.street_id
                        {category_condition}
                    ) AS category_count,

                    (
                        SELECT COUNT(DISTINCT stores.store_id)
                        FROM stores
                        JOIN store_tags
                            ON stores.store_id = store_tags.store_id
                        WHERE stores.street_id = shopping_streets.street_id
                        {tag_condition}
                    ) AS tag_count

                FROM shopping_streets
            )

            SELECT
                *,
                category_count + tag_count AS total_count,
                RANK() OVER (
                    ORDER BY category_count + tag_count DESC
                ) AS ranking
            FROM scored
            WHERE
                (? = 0 OR category_count > 0)
                AND
                (? = 0 OR tag_count > 0)
            ORDER BY
                total_count DESC,
                street_name ASC
        """

        params.extend([
            1 if category_ids else 0,
            1 if tag_ids else 0
        ])

        results = db.execute(sql, params).fetchall()

    return render_template(
        "search_results.html",
        results=results,
        selected_category_ids=[str(value) for value in category_ids],
        selected_tag_ids=[str(value) for value in tag_ids],
        has_search=bool(category_ids or tag_ids)
    )


@app.route("/shopping-streets/<int:street_id>")
def shopping_street_detail(street_id):
    db = get_db()

    # 商店街情報を取得
    street = db.execute(
        """
        SELECT *
        FROM shopping_streets
        WHERE street_id = ?
        """,
        (street_id,)
    ).fetchone()

    if street is None:
        abort(404)

    # その商店街に所属する店舗を取得
    stores = db.execute(
        """
        SELECT
            stores.store_id,
            stores.store_name,
            stores.description,
            stores.address,
            categories.category_name,
            GROUP_CONCAT(DISTINCT tags.tag_name) AS tag_names
        FROM stores
        LEFT JOIN categories
            ON stores.category_id = categories.category_id
        LEFT JOIN store_tags
            ON stores.store_id = store_tags.store_id
        LEFT JOIN tags
            ON store_tags.tag_id = tags.tag_id
        WHERE stores.street_id = ?
        GROUP BY stores.store_id
        ORDER BY stores.store_name ASC
        """,
        (street_id,)
    ).fetchall()

    return render_template(
        "shopping_street_detail.html",
        street=street,
        stores=stores
    )

# 商店街周辺マップ画面
@app.route("/shopping-streets/<int:street_id>/map")
def shopping_street_map(street_id):
    db = get_db()

    # 商店街情報を取得
    street = db.execute(
        """
        SELECT
            street_id,
            street_name,
            address,
            latitude,
            longitude
        FROM shopping_streets
        WHERE street_id = ?
        """,
        (street_id,)
    ).fetchone()

    # 存在しない商店街の場合は404
    if street is None:
        abort(404)

    return render_template(
        "shopping_street_map.html",
        street=street,
        selected_category_ids=request.args.getlist("category_ids"),
        selected_tag_ids=request.args.getlist("tag_ids")
    )
    
    
# 商店街までのナビ画面
@app.route("/shopping-streets/<int:street_id>/navigation")
def shopping_street_navigation(street_id):
    db = get_db()

    street = db.execute("""
        SELECT
            street_id,
            street_name,
            address,
            latitude,
            longitude
        FROM shopping_streets
        WHERE street_id = ?
    """, (street_id,)).fetchone()

    if street is None:
        abort(404)

    # 緯度・経度が未登録の場合はナビを利用できない
    if street["latitude"] is None or street["longitude"] is None:
        flash("この商店街には位置情報が登録されていません。")
        return redirect(url_for(
            "shopping_street_map",
            street_id=street_id
        ))

    return render_template(
        "navigation.html",
        street=street,
        selected_category_ids=request.args.getlist("category_ids"),
        selected_tag_ids=request.args.getlist("tag_ids")
    )

    
# データベース接続確認
@app.route("/db-check")
def db_check():
    db = get_db()

    tables = db.execute("""
        SELECT name
        FROM sqlite_master
        WHERE type = 'table'
        ORDER BY name
    """).fetchall()

    table_names = [row["name"] for row in tables]

    return jsonify({
        "database": "接続成功",
        "tables": table_names
    })


# ユーザ登録
@app.route("/register", methods=["GET", "POST"])
def register():

    if request.method == "POST":

        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        password_confirm = request.form.get("password_confirm", "")

        # 入力チェック
        if not username or not password or not password_confirm:
            flash("すべての項目を入力してください。")

        elif len(username) < 3:
            flash("ユーザ名は3文字以上にしてください。")

        elif len(password) < 8:
            flash("パスワードは8文字以上にしてください。")

        elif password != password_confirm:
            flash("パスワードが一致しません。")

        else:
            db = get_db()

            # ユーザ名の重複確認
            existing_user = db.execute(
                "SELECT user_id FROM users WHERE username = ?",
                (username,)
            ).fetchone()

            if existing_user:
                flash("このユーザ名はすでに使用されています。")

            else:
                # パスワードをハッシュ化
                password_hash = generate_password_hash(password)

                try:
                    db.execute("""
                        INSERT INTO users (username, password_hash, role)
                        VALUES (?, ?, 'user')
                    """, (username, password_hash))

                    db.commit()

                    flash("ユーザ登録が完了しました！")
                    return redirect(url_for("register"))

                except sqlite3.IntegrityError:
                    db.rollback()
                    flash("ユーザ登録に失敗しました。")

    return render_template("register.html")


# 管理者専用ページ
@app.route("/admin")
def admin():

    # ログインしていない場合
    if "user_id" not in session:
        return redirect(url_for("login"))

    # 管理者以外の場合
    if session.get("role") != "admin":
        abort(403)

    return render_template("admin.html")


# ログイン
@app.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "POST":

        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        db = get_db()

        # ユーザ情報を取得
        user = db.execute("""
            SELECT user_id, username, password_hash, role
            FROM users
            WHERE username = ?
        """, (username,)).fetchone()

        # ユーザとパスワードを確認
        if user is None or not check_password_hash(
            user["password_hash"], password
        ):
            flash("ユーザ名またはパスワードが正しくありません。")

        else:
            # セッションを初期化
            session.clear()

            # ログイン情報を保存
            session["user_id"] = user["user_id"]
            session["username"] = user["username"]
            session["role"] = user["role"]

            return redirect(url_for("mypage"))

    return render_template("login.html")


# マイページ
@app.route("/mypage")
def mypage():

    # ログイン確認
    if "user_id" not in session:
        return redirect(url_for("login"))

    return render_template(
        "mypage.html",
        username=session["username"],
        role=session["role"]
    )


# ログアウト
@app.route("/logout", methods=["POST"])
def logout():

    session.clear()

    flash("ログアウトしました。")

    return redirect(url_for("login"))



# 商店街一覧
@app.route("/admin/shopping-streets")
def shopping_street_list():
    if "user_id" not in session:
        return redirect(url_for("login"))

    if session.get("role") != "admin":
        abort(403)

    db = get_db()

    # 検索キーワードを取得
    search_query = request.args.get("q", "").strip()

    if search_query:
        shopping_streets = db.execute("""
            SELECT
                street_id,
                street_name,
                address,
                description
            FROM shopping_streets
            WHERE street_name LIKE ?
            ORDER BY street_id DESC
        """, (f"%{search_query}%",)).fetchall()
    else:
        shopping_streets = db.execute("""
            SELECT
                street_id,
                street_name,
                address,
                description
            FROM shopping_streets
            ORDER BY street_id DESC
        """).fetchall()

    return render_template(
        "shopping_street_list.html",
        shopping_streets=shopping_streets,
        search_query=search_query
    )

    

# 商店街の新規登録
@app.route("/admin/shopping-streets/new", methods=["GET", "POST"])
def shopping_street_new():
    if "user_id" not in session:
        return redirect(url_for("login"))

    if session.get("role") != "admin":
        abort(403)

    if request.method == "POST":
        street_name = request.form.get("street_name", "").strip()
        address = request.form.get("address", "").strip()
        description = request.form.get("description", "").strip()

        latitude_text = request.form.get("latitude", "").strip()
        longitude_text = request.form.get("longitude", "").strip()

        if not street_name or not address:
            flash("商店街名と住所は必須です。")

        elif bool(latitude_text) != bool(longitude_text):
            flash("緯度と経度は両方入力してください。")

        else:
            try:
                latitude = float(latitude_text) if latitude_text else None
                longitude = float(longitude_text) if longitude_text else None

                if latitude is not None and not -90 <= latitude <= 90:
                    raise ValueError

                if longitude is not None and not -180 <= longitude <= 180:
                    raise ValueError

                db = get_db()

                db.execute("""
                    INSERT INTO shopping_streets (
                        street_name,
                        address,
                        description,
                        latitude,
                        longitude
                    )
                    VALUES (?, ?, ?, ?, ?)
                """, (
                    street_name,
                    address,
                    description,
                    latitude,
                    longitude
                ))

                db.commit()

                flash("商店街を登録しました。")
                return redirect(url_for("shopping_street_list"))

            except ValueError:
                flash("緯度・経度は正しい数値で入力してください。")

    return render_template("shopping_street_new.html")

# 商店街の編集
@app.route("/admin/shopping-streets/<int:street_id>/edit", methods=["GET", "POST"])
def shopping_street_edit(street_id):
    if "user_id" not in session:
        return redirect(url_for("login"))

    if session.get("role") != "admin":
        abort(403)

    db = get_db()

    street = db.execute("""
        SELECT *
        FROM shopping_streets
        WHERE street_id = ?
    """, (street_id,)).fetchone()

    if street is None:
        abort(404)

    if request.method == "POST":
        street_name = request.form.get("street_name", "").strip()
        address = request.form.get("address", "").strip()
        description = request.form.get("description", "").strip()
        latitude_text = request.form.get("latitude", "").strip()
        longitude_text = request.form.get("longitude", "").strip()

        if not street_name or not address:
            flash("商店街名と住所は必須です。")

        elif bool(latitude_text) != bool(longitude_text):
            flash("緯度と経度は両方入力してください。")

        else:
            try:
                latitude = float(latitude_text) if latitude_text else None
                longitude = float(longitude_text) if longitude_text else None

                if latitude is not None and not -90 <= latitude <= 90:
                    raise ValueError

                if longitude is not None and not -180 <= longitude <= 180:
                    raise ValueError

                db.execute("""
                    UPDATE shopping_streets
                    SET street_name = ?,
                        address = ?,
                        description = ?,
                        latitude = ?,
                        longitude = ?
                    WHERE street_id = ?
                """, (
                    street_name,
                    address,
                    description,
                    latitude,
                    longitude,
                    street_id
                ))

                db.commit()
                flash("商店街情報を更新しました。")
                return redirect(url_for("shopping_street_list"))

            except ValueError:
                flash("緯度・経度は正しい数値で入力してください。")

    return render_template(
        "shopping_street_edit.html",
        street=street
    )

# 商店街の削除
@app.route("/admin/shopping-streets/<int:street_id>/delete", methods=["POST"])
def shopping_street_delete(street_id):
    if "user_id" not in session:
        return redirect(url_for("login"))

    if session.get("role") != "admin":
        abort(403)

    db = get_db()

    street = db.execute("""
        SELECT street_id
        FROM shopping_streets
        WHERE street_id = ?
    """, (street_id,)).fetchone()

    if street is None:
        abort(404)

    # 商店街に登録されている店舗数を確認
    store_count = db.execute("""
        SELECT COUNT(*)
        FROM stores
        WHERE street_id = ?
    """, (street_id,)).fetchone()[0]

    if store_count > 0:
        flash("店舗が登録されている商店街は削除できません。先に店舗情報を整理してください。")
        return redirect(url_for("shopping_street_list"))

    db.execute("""
        DELETE FROM shopping_streets
        WHERE street_id = ?
    """, (street_id,))

    db.commit()

    flash("商店街を削除しました。")
    return redirect(url_for("shopping_street_list"))


# 商店街ごとの店舗一覧
@app.route("/admin/shopping-streets/<int:street_id>/stores")
def shopping_street_store_list(street_id):
    if "user_id" not in session:
        return redirect(url_for("login"))

    if session.get("role") != "admin":
        abort(403)

    db = get_db()

    # 商店街情報を取得
    street = db.execute("""
        SELECT street_id, street_name
        FROM shopping_streets
        WHERE street_id = ?
    """, (street_id,)).fetchone()

    if street is None:
        abort(404)

    # 検索キーワードを取得
    search_query = request.args.get("q", "").strip()

    # 該当する商店街の店舗だけを取得
    if search_query:
        stores = db.execute("""
            SELECT
                stores.store_id,
                stores.store_name,
                stores.address,
                stores.description,
                categories.category_name
            FROM stores
            LEFT JOIN categories
                ON stores.category_id = categories.category_id
            WHERE stores.street_id = ?
              AND stores.store_name LIKE ?
            ORDER BY stores.store_id DESC
        """, (
            street_id,
            f"%{search_query}%"
        )).fetchall()
    else:
        stores = db.execute("""
            SELECT
                stores.store_id,
                stores.store_name,
                stores.address,
                stores.description,
                categories.category_name
            FROM stores
            LEFT JOIN categories
                ON stores.category_id = categories.category_id
            WHERE stores.street_id = ?
            ORDER BY stores.store_id DESC
        """, (street_id,)).fetchall()

    return render_template(
        "shopping_street_store_list.html",
        street=street,
        stores=stores,
        search_query=search_query
    )



# 店舗の新規登録
@app.route(
    "/admin/shopping-streets/<int:street_id>/stores/new",
    methods=["GET", "POST"]
)
def store_new(street_id):
    if "user_id" not in session:
        return redirect(url_for("login"))

    if session.get("role") != "admin":
        abort(403)

    db = get_db()

    street = db.execute("""
        SELECT street_id, street_name
        FROM shopping_streets
        WHERE street_id = ?
    """, (street_id,)).fetchone()

    if street is None:
        abort(404)

    categories = db.execute("""
        SELECT category_id, category_name
        FROM categories
        ORDER BY category_name
    """).fetchall()

    tags = db.execute("""
        SELECT tag_id, tag_name
        FROM tags
        ORDER BY tag_name
    """).fetchall()

    selected_tag_ids = []

    if request.method == "POST":
        store_name = request.form.get(
            "store_name", ""
        ).strip()

        category_id_text = request.form.get(
            "category_id", ""
        ).strip()

        description = request.form.get(
            "description", ""
        ).strip()

        address = request.form.get(
            "address", ""
        ).strip()

        google_place_id = request.form.get(
            "google_place_id", ""
        ).strip()

        raw_tag_ids = request.form.getlist("tag_ids")
        selected_tag_ids = raw_tag_ids

        tag_ids = get_valid_tag_ids(db, raw_tag_ids)

        if not store_name:
            flash("店舗名を入力してください。")

        elif tag_ids is None:
            flash("タグは存在するものから最大3つまで選択してください。")

        else:
            try:
                category_id = (
                    int(category_id_text)
                    if category_id_text else None
                )

                if category_id is not None:
                    category = db.execute("""
                        SELECT category_id
                        FROM categories
                        WHERE category_id = ?
                    """, (category_id,)).fetchone()

                    if category is None:
                        raise ValueError

                cursor = db.execute("""
                    INSERT INTO stores (
                        street_id,
                        category_id,
                        store_name,
                        description,
                        address,
                        google_place_id
                    )
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (
                    street_id,
                    category_id,
                    store_name,
                    description,
                    address,
                    google_place_id or None
                ))

                # 登録した店舗のIDを取得
                store_id = cursor.lastrowid

                # 選択されたタグを店舗に関連付ける
                db.executemany("""
                    INSERT INTO store_tags (
                        store_id,
                        tag_id
                    )
                    VALUES (?, ?)
                """, [
                    (store_id, tag_id)
                    for tag_id in tag_ids
                ])

                db.commit()

                flash("店舗を登録しました。")

                return redirect(url_for(
                    "shopping_street_store_list",
                    street_id=street_id
                ))

            except ValueError:
                db.rollback()
                flash("ジャンルの選択が正しくありません。")

            except sqlite3.IntegrityError:
                db.rollback()
                flash("店舗の登録に失敗しました。入力内容を確認してください。")

    return render_template(
        "store_new.html",
        street=street,
        categories=categories,
        tags=tags,
        selected_tag_ids=selected_tag_ids
    )



# 店舗の編集
@app.route(
    "/admin/stores/<int:store_id>/edit",
    methods=["GET", "POST"]
)
def store_edit(store_id):
    if "user_id" not in session:
        return redirect(url_for("login"))

    if session.get("role") != "admin":
        abort(403)

    db = get_db()

    store_row = db.execute("""
        SELECT *
        FROM stores
        WHERE store_id = ?
    """, (store_id,)).fetchone()

    if store_row is None:
        abort(404)

    store = dict(store_row)

    categories = db.execute("""
        SELECT category_id, category_name
        FROM categories
        ORDER BY category_name
    """).fetchall()

    tags = db.execute("""
        SELECT tag_id, tag_name
        FROM tags
        ORDER BY tag_name
    """).fetchall()

    # 現在店舗に設定されているタグを取得
    selected_tag_ids = [
        str(row["tag_id"])
        for row in db.execute("""
            SELECT tag_id
            FROM store_tags
            WHERE store_id = ?
        """, (store_id,)).fetchall()
    ]

    if request.method == "POST":
        store_name = request.form.get(
            "store_name", ""
        ).strip()

        category_id_text = request.form.get(
            "category_id", ""
        ).strip()

        description = request.form.get(
            "description", ""
        ).strip()

        address = request.form.get(
            "address", ""
        ).strip()

        google_place_id = request.form.get(
            "google_place_id", ""
        ).strip()

        raw_tag_ids = request.form.getlist("tag_ids")
        selected_tag_ids = raw_tag_ids

        # 入力内容を画面に保持
        store.update({
            "store_name": store_name,
            "category_id": category_id_text,
            "description": description,
            "address": address,
            "google_place_id": google_place_id
        })

        tag_ids = get_valid_tag_ids(db, raw_tag_ids)

        if not store_name:
            flash("店舗名を入力してください。")

        elif tag_ids is None:
            flash("タグは存在するものから最大3つまで選択してください。")

        else:
            try:
                category_id = (
                    int(category_id_text)
                    if category_id_text else None
                )

                if category_id is not None:
                    category = db.execute("""
                        SELECT category_id
                        FROM categories
                        WHERE category_id = ?
                    """, (category_id,)).fetchone()

                    if category is None:
                        raise ValueError

                # 店舗情報を更新
                db.execute("""
                    UPDATE stores
                    SET category_id = ?,
                        store_name = ?,
                        description = ?,
                        address = ?,
                        google_place_id = ?
                    WHERE store_id = ?
                """, (
                    category_id,
                    store_name,
                    description,
                    address,
                    google_place_id or None,
                    store_id
                ))

                # 既存のタグとの関連付けを削除
                db.execute("""
                    DELETE FROM store_tags
                    WHERE store_id = ?
                """, (store_id,))

                # 新しく選択されたタグを関連付ける
                db.executemany("""
                    INSERT INTO store_tags (
                        store_id,
                        tag_id
                    )
                    VALUES (?, ?)
                """, [
                    (store_id, tag_id)
                    for tag_id in tag_ids
                ])

                db.commit()

                flash("店舗情報を更新しました。")

                return redirect(url_for(
                    "shopping_street_store_list",
                    street_id=store["street_id"]
                ))

            except ValueError:
                db.rollback()
                flash("ジャンルの選択が正しくありません。")

            except sqlite3.IntegrityError:
                db.rollback()
                flash("店舗情報の更新に失敗しました。入力内容を確認してください。")

    return render_template(
        "store_edit.html",
        store=store,
        categories=categories,
        tags=tags,
        selected_tag_ids=selected_tag_ids
    )



# 店舗の削除
@app.route("/admin/stores/<int:store_id>/delete", methods=["POST"])
def store_delete(store_id):
    if "user_id" not in session:
        return redirect(url_for("login"))

    if session.get("role") != "admin":
        abort(403)

    db = get_db()

    # 削除対象の店舗を取得
    store = db.execute("""
        SELECT store_id, street_id
        FROM stores
        WHERE store_id = ?
    """, (store_id,)).fetchone()

    if store is None:
        abort(404)

    street_id = store["street_id"]

    # 店舗に紐づくタグを先に削除
    db.execute("""
        DELETE FROM store_tags
        WHERE store_id = ?
    """, (store_id,))

    # 店舗を削除
    db.execute("""
        DELETE FROM stores
        WHERE store_id = ?
    """, (store_id,))

    db.commit()

    flash("店舗を削除しました。")

    return redirect(url_for(
        "shopping_street_store_list",
        street_id=street_id
    ))



# =========================
# ジャンル管理
# =========================

# ジャンル一覧
@app.route("/admin/categories")
def category_list():
    if "user_id" not in session:
        return redirect(url_for("login"))

    if session.get("role") != "admin":
        abort(403)

    db = get_db()

    categories = db.execute("""
        SELECT
            categories.category_id,
            categories.category_name,
            COUNT(stores.store_id) AS store_count
        FROM categories
        LEFT JOIN stores
            ON categories.category_id = stores.category_id
        GROUP BY
            categories.category_id,
            categories.category_name
        ORDER BY categories.category_id DESC
    """).fetchall()

    return render_template(
        "category_list.html",
        categories=categories
    )


# ジャンルの新規登録
@app.route("/admin/categories/new", methods=["GET", "POST"])
def category_new():
    if "user_id" not in session:
        return redirect(url_for("login"))

    if session.get("role") != "admin":
        abort(403)

    if request.method == "POST":
        category_name = request.form.get(
            "category_name", ""
        ).strip()

        if not category_name:
            flash("ジャンル名を入力してください。")

        else:
            db = get_db()

            try:
                db.execute("""
                    INSERT INTO categories (category_name)
                    VALUES (?)
                """, (category_name,))

                db.commit()

                flash("ジャンルを登録しました。")
                return redirect(url_for("category_list"))

            except sqlite3.IntegrityError:
                db.rollback()
                flash("このジャンル名はすでに登録されています。")

    return render_template(
        "category_form.html",
        category=None,
        page_title="ジャンル登録",
        submit_label="登録"
    )


# ジャンルの編集
@app.route(
    "/admin/categories/<int:category_id>/edit",
    methods=["GET", "POST"]
)
def category_edit(category_id):
    if "user_id" not in session:
        return redirect(url_for("login"))

    if session.get("role") != "admin":
        abort(403)

    db = get_db()

    category = db.execute("""
        SELECT *
        FROM categories
        WHERE category_id = ?
    """, (category_id,)).fetchone()

    if category is None:
        abort(404)

    if request.method == "POST":
        category_name = request.form.get(
            "category_name", ""
        ).strip()

        if not category_name:
            flash("ジャンル名を入力してください。")

        else:
            try:
                db.execute("""
                    UPDATE categories
                    SET category_name = ?
                    WHERE category_id = ?
                """, (category_name, category_id))

                db.commit()

                flash("ジャンルを更新しました。")
                return redirect(url_for("category_list"))

            except sqlite3.IntegrityError:
                db.rollback()
                flash("このジャンル名はすでに登録されています。")

    return render_template(
        "category_form.html",
        category=category,
        page_title="ジャンル編集",
        submit_label="更新"
    )


# ジャンルの削除
@app.route(
    "/admin/categories/<int:category_id>/delete",
    methods=["POST"]
)
def category_delete(category_id):
    if "user_id" not in session:
        return redirect(url_for("login"))

    if session.get("role") != "admin":
        abort(403)

    db = get_db()

    category = db.execute("""
        SELECT category_id, category_name
        FROM categories
        WHERE category_id = ?
    """, (category_id,)).fetchone()

    if category is None:
        abort(404)

    # このジャンルを使用している店舗数を確認
    store_count = db.execute("""
        SELECT COUNT(*)
        FROM stores
        WHERE category_id = ?
    """, (category_id,)).fetchone()[0]

    # 使用中の場合は削除させない
    if store_count > 0:
        flash(
            "このジャンルを使用している店舗があります。"
            "先に店舗のジャンルを変更してください。"
        )
        return redirect(url_for("category_list"))

    db.execute("""
        DELETE FROM categories
        WHERE category_id = ?
    """, (category_id,))

    db.commit()

    flash("ジャンルを削除しました。")
    return redirect(url_for("category_list"))



# =========================
# タグ管理
# =========================

# タグ一覧
@app.route("/admin/tags")
def tag_list():
    if "user_id" not in session:
        return redirect(url_for("login"))

    if session.get("role") != "admin":
        abort(403)

    db = get_db()

    tags = db.execute("""
        SELECT
            tags.tag_id,
            tags.tag_name,
            COUNT(store_tags.store_id) AS store_count
        FROM tags
        LEFT JOIN store_tags
            ON tags.tag_id = store_tags.tag_id
        GROUP BY
            tags.tag_id,
            tags.tag_name
        ORDER BY tags.tag_id DESC
    """).fetchall()

    return render_template(
        "tag_list.html",
        tags=tags
    )


# タグの新規登録
@app.route("/admin/tags/new", methods=["GET", "POST"])
def tag_new():
    if "user_id" not in session:
        return redirect(url_for("login"))

    if session.get("role") != "admin":
        abort(403)

    if request.method == "POST":
        tag_name = request.form.get("tag_name", "").strip()

        if not tag_name:
            flash("タグ名を入力してください。")

        else:
            db = get_db()

            try:
                db.execute("""
                    INSERT INTO tags (tag_name)
                    VALUES (?)
                """, (tag_name,))

                db.commit()

                flash("タグを登録しました。")
                return redirect(url_for("tag_list"))

            except sqlite3.IntegrityError:
                db.rollback()
                flash("このタグ名はすでに登録されています。")

    return render_template(
        "tag_form.html",
        tag=None,
        page_title="タグ登録",
        submit_label="登録"
    )


# タグの編集
@app.route(
    "/admin/tags/<int:tag_id>/edit",
    methods=["GET", "POST"]
)
def tag_edit(tag_id):
    if "user_id" not in session:
        return redirect(url_for("login"))

    if session.get("role") != "admin":
        abort(403)

    db = get_db()

    tag = db.execute("""
        SELECT *
        FROM tags
        WHERE tag_id = ?
    """, (tag_id,)).fetchone()

    if tag is None:
        abort(404)

    if request.method == "POST":
        tag_name = request.form.get("tag_name", "").strip()

        if not tag_name:
            flash("タグ名を入力してください。")

        else:
            try:
                db.execute("""
                    UPDATE tags
                    SET tag_name = ?
                    WHERE tag_id = ?
                """, (tag_name, tag_id))

                db.commit()

                flash("タグを更新しました。")
                return redirect(url_for("tag_list"))

            except sqlite3.IntegrityError:
                db.rollback()
                flash("このタグ名はすでに登録されています。")

    return render_template(
        "tag_form.html",
        tag=tag,
        page_title="タグ編集",
        submit_label="更新"
    )


# タグの削除
@app.route(
    "/admin/tags/<int:tag_id>/delete",
    methods=["POST"]
)
def tag_delete(tag_id):
    if "user_id" not in session:
        return redirect(url_for("login"))

    if session.get("role") != "admin":
        abort(403)

    db = get_db()

    tag = db.execute("""
        SELECT tag_id, tag_name
        FROM tags
        WHERE tag_id = ?
    """, (tag_id,)).fetchone()

    if tag is None:
        abort(404)

    # このタグを使用している店舗数を確認
    store_count = db.execute("""
        SELECT COUNT(*)
        FROM store_tags
        WHERE tag_id = ?
    """, (tag_id,)).fetchone()[0]

    # 使用中の場合は削除させない
    if store_count > 0:
        flash(
            "このタグを使用している店舗があります。"
            "先に店舗との関連付けを解除してください。"
        )
        return redirect(url_for("tag_list"))

    db.execute("""
        DELETE FROM tags
        WHERE tag_id = ?
    """, (tag_id,))

    db.commit()

    flash("タグを削除しました。")
    return redirect(url_for("tag_list"))



if __name__ == "__main__":
    app.run(debug=True)
