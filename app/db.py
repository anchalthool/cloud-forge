import sqlite3

DB_PATH = "metadata.db"


def get_connection():
    return sqlite3.connect(DB_PATH)


def init_db():
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS template_requests (
            request_id TEXT PRIMARY KEY,
            user_request TEXT NOT NULL,
            template_type TEXT NOT NULL,
            file_path TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL,
            approved_at TEXT,
            s3_path TEXT
        )
    """)

    conn.commit()
    conn.close()

def save_request(
    request_id,
    user_request,
    template_type,
    file_path,
    status,
    created_at
):
    print("Saving request:", request_id)
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        INSERT INTO template_requests
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        request_id,
        user_request,
        template_type,
        file_path,
        status,
        created_at,
        None,
        None
    ))

    conn.commit()
    conn.close()

def get_request(request_id):
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT *
        FROM template_requests
        WHERE request_id = ?
    """, (request_id,))

    row = cursor.fetchone()

    conn.close()

    return row