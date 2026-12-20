import csv
import io
import os
import re
import sqlite3
import tempfile
import uuid
from flask import Flask, flash, redirect, render_template, request, send_file, session, url_for

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "dev-termux-change-me")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)

ALLOWED_EXTENSIONS = {"csv"}
MAX_ROWS_PER_PAGE = 50
FORBIDDEN_SQL = re.compile(
    r"\b(ATTACH|DETACH|DROP|ALTER|CREATE|INSERT|UPDATE|DELETE|REPLACE|VACUUM|REINDEX|SAVEPOINT|RELEASE)\b",
    re.IGNORECASE,
)


def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def sanitize_col(name: str, idx: int) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_]", "_", (name or "").strip().lower())
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    if not cleaned or cleaned[0].isdigit():
        cleaned = f"col_{idx}"
    return cleaned


def validate_sql_read_only(sql: str) -> tuple[bool, str]:
    cleaned = sql.strip()
    if not cleaned:
        return False, "Query SQL tidak boleh kosong."
    without_trailing = cleaned[:-1].strip() if cleaned.endswith(";") else cleaned
    if ";" in without_trailing:
        return False, "Hanya satu statement SQL yang diizinkan."
    if FORBIDDEN_SQL.search(without_trailing):
        return False, "Query ditolak: hanya query baca (SELECT / WITH / PRAGMA) yang diizinkan."
    first_word = re.split(r"\s+", without_trailing, maxsplit=1)[0].upper()
    if first_word not in {"SELECT", "WITH", "PRAGMA"}:
        return False, "Query harus diawali SELECT, WITH, atau PRAGMA."
    return True, ""


def get_session_db_path() -> str | None:
    db_id = session.get("db_id")
    if not db_id:
        return None
    path = os.path.join(UPLOAD_DIR, f"{db_id}.sqlite")
    return path if os.path.exists(path) else None


def load_csv_to_sqlite(csv_bytes: bytes, delimiter: str = ",") -> tuple[str, list[str], int]:
    text = csv_bytes.decode("utf-8-sig", errors="replace")
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    rows = list(reader)
    if not rows:
        raise ValueError("File CSV kosong.")

    raw_headers = rows[0]
    headers = []
    seen = {}
    for i, h in enumerate(raw_headers):
        base = sanitize_col(h, i)
        count = seen.get(base, 0) + 1
        seen[base] = count
        headers.append(base if count == 1 else f"{base}_{count}")

    db_id = uuid.uuid4().hex
    db_path = os.path.join(UPLOAD_DIR, f"{db_id}.sqlite")

    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        col_defs = ", ".join(f'"{h}" TEXT' for h in headers)
        cur.execute(f"CREATE TABLE data ({col_defs})")

        data_rows = rows[1:]
        placeholders = ", ".join("?" for _ in headers)
        normalized = []
        for r in data_rows:
            if not any(cell.strip() for cell in r):
                continue
            padded = (r + [""] * len(headers))[: len(headers)]
            normalized.append(padded)

        if normalized:
            cur.executemany(f"INSERT INTO data VALUES ({placeholders})", normalized)
        conn.commit()
    finally:
        conn.close()

    return db_id, headers, len(normalized)


def execute_paginated_query(db_path: str, sql: str, page: int, per_page: int = MAX_ROWS_PER_PAGE):
    page = max(1, page)
    offset = (page - 1) * per_page

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        cur = conn.cursor()
        clean_sql = sql.strip().rstrip(";")
        first_word = re.split(r"\s+", clean_sql, maxsplit=1)[0].upper()

        if first_word in {"SELECT", "WITH"}:
            count_cur = conn.cursor()
            count_cur.execute(f"SELECT COUNT(*) FROM ({clean_sql}) AS sub")
            total_rows = count_cur.fetchone()[0]
            cur.execute(f"SELECT * FROM ({clean_sql}) AS sub LIMIT ? OFFSET ?", (per_page, offset))
            columns = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
            return columns, rows, total_rows

        cur.execute(clean_sql)
        all_rows = cur.fetchall()
        columns = [d[0] for d in cur.description] if cur.description else []
        total_rows = len(all_rows)
        return columns, all_rows[offset : offset + per_page], total_rows
    finally:
        conn.close()


@app.route("/", methods=["GET", "POST"])
def index():
    db_path = get_session_db_path()
    sql = session.get("last_sql", "SELECT * FROM data")
    page = request.args.get("page", 1, type=int)

    if request.method == "POST":
        action = request.form.get("action", "query")

        if action == "upload":
            file = request.files.get("csv_file")
            delimiter = request.form.get("delimiter", ",")
            if delimiter not in {",", ";", "\t"}:
                delimiter = ","
            if not file or not file.filename or not allowed_file(file.filename):
                flash("Pilih file .csv yang valid.", "error")
                return redirect(url_for("index"))
            try:
                old_path = get_session_db_path()
                db_id, headers, row_count = load_csv_to_sqlite(file.read(), delimiter=delimiter)
                session["db_id"] = db_id
                session["csv_name"] = file.filename
                session["headers"] = headers
                session["row_count"] = row_count
                session["last_sql"] = "SELECT * FROM data"
                if old_path and os.path.exists(old_path):
                    os.remove(old_path)
                flash(f"Berhasil memuat {row_count} baris dari {file.filename}.", "success")
            except Exception as exc:
                flash(f"Gagal memproses CSV: {exc}", "error")
            return redirect(url_for("index"))

        if action == "query":
            candidate_sql = request.form.get("sql", "SELECT * FROM data")
            ok, reason = validate_sql_read_only(candidate_sql)
            if not ok:
                flash(reason, "error")
                return redirect(url_for("index"))
            session["last_sql"] = candidate_sql.strip()
            return redirect(url_for("index", page=1))

    columns, rows, total_rows = [], [], 0
    error_msg = None

    if db_path:
        ok, reason = validate_sql_read_only(sql)
        if not ok:
            error_msg = reason
        else:
            try:
                columns, rows, total_rows = execute_paginated_query(db_path, sql, page=page)
            except Exception as exc:
                error_msg = f"SQL Error: {exc}"

    total_pages = max(1, (total_rows + MAX_ROWS_PER_PAGE - 1) // MAX_ROWS_PER_PAGE) if total_rows else 1

    return render_template(
        "index.html",
        has_db=bool(db_path),
        csv_name=session.get("csv_name"),
        headers=session.get("headers", []),
        row_count=session.get("row_count", 0),
        sql=sql,
        columns=columns,
        rows=rows,
        page=page,
        total_pages=total_pages,
        total_rows=total_rows,
        error_msg=error_msg,
    )


@app.route("/export")
def export_csv():
    db_path = get_session_db_path()
    if not db_path:
        flash("Belum ada dataset aktif untuk diekspor.", "error")
        return redirect(url_for("index"))

    sql = session.get("last_sql", "SELECT * FROM data")
    ok, reason = validate_sql_read_only(sql)
    if not ok:
        flash(reason, "error")
        return redirect(url_for("index"))

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        cur = conn.cursor()
        cur.execute(sql.strip().rstrip(";"))
        cols = [d[0] for d in cur.description] if cur.description else []
        rows = cur.fetchall()
    finally:
        conn.close()

    buf = io.StringIO()
    writer = csv.writer(buf)
    if cols:
        writer.writerow(cols)
    writer.writerows(rows)

    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".csv")
    tmp.write(buf.getvalue().encode("utf-8-sig"))
    tmp.close()

    return send_file(
        tmp.name,
        mimetype="text/csv",
        as_attachment=True,
        download_name="query_result.csv",
    )


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
