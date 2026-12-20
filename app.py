import csv, io, os, re, sqlite3, tempfile, uuid
from flask import Flask, after_this_request, flash, redirect, render_template, request, send_file, session, url_for

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "dev-termux-change-me")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)

ALLOWED_EXTENSIONS = {"csv"}
MAX_ROWS_PER_PAGE = 50
MAX_CHART_ROWS = 30
FORBIDDEN_SQL = re.compile(
    r"\b(ATTACH|DETACH|DROP|ALTER|CREATE|INSERT|UPDATE|DELETE|REPLACE|VACUUM|REINDEX|SAVEPOINT|RELEASE)\b",
    re.IGNORECASE,
)

def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS

def sanitize_ident(name: str, fallback: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_]", "_", (name or "").strip().lower())
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    return fallback if (not cleaned or cleaned[0].isdigit()) else cleaned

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

def get_or_create_db_path() -> str:
    path = get_session_db_path()
    if path:
        return path
    db_id = uuid.uuid4().hex
    session["db_id"] = db_id
    return os.path.join(UPLOAD_DIR, f"{db_id}.sqlite")

def list_tables_and_columns(db_path: str) -> dict[str, list[str]]:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        cur = conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")
        tables = [r[0] for r in cur.fetchall()]
        schema = {}
        for t in tables:
            cur.execute(f'PRAGMA table_info("{t}")')
            schema[t] = [row[1] for row in cur.fetchall()]
        return schema
    finally:
        conn.close()

def load_csv_to_table(db_path: str, filename: str, csv_bytes: bytes, delimiter: str = ",") -> tuple[str, list[str], int]:
    text = csv_bytes.decode("utf-8-sig", errors="replace")
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    if not rows:
        raise ValueError("File CSV kosong.")
    stem = os.path.splitext(os.path.basename(filename))[0]
    table_name = sanitize_ident(stem, "dataset")
    headers, seen = [], {}
    for i, h in enumerate(rows[0]):
        base = sanitize_ident(h, f"col_{i}")
        c = seen.get(base, 0) + 1
        seen[base] = c
        headers.append(base if c == 1 else f"{base}_{c}")
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        cur.execute(f'DROP TABLE IF EXISTS "{table_name}"')
        cur.execute(f'CREATE TABLE "{table_name}" ({", ".join(f"{chr(34)}{h}{chr(34)} TEXT" for h in headers)})')
        normalized = [(r + [""] * len(headers))[: len(headers)] for r in rows[1:] if any(cell.strip() for cell in r)]
        if normalized:
            cur.executemany(f'INSERT INTO "{table_name}" VALUES ({", ".join("?" for _ in headers)})', normalized)
        conn.commit()
    finally:
        conn.close()
    return table_name, headers, len(normalized)

def execute_paginated_query(db_path: str, sql: str, page: int, per_page: int = MAX_ROWS_PER_PAGE):
    page = max(1, page)
    offset = (page - 1) * per_page
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        cur = conn.cursor()
        clean_sql = sql.strip().rstrip(";")
        first_word = re.split(r"\s+", clean_sql, maxsplit=1)[0].upper()
        if first_word in {"SELECT", "WITH"}:
            total_rows = conn.execute(f"SELECT COUNT(*) FROM ({clean_sql}) AS sub").fetchone()[0]
            cur.execute(f"SELECT * FROM ({clean_sql}) AS sub LIMIT ? OFFSET ?", (per_page, offset))
            cols = [d[0] for d in cur.description] if cur.description else []
            return cols, cur.fetchall(), total_rows
        cur.execute(clean_sql)
        all_rows = cur.fetchall()
        cols = [d[0] for d in cur.description] if cur.description else []
        return cols, all_rows[offset : offset + per_page], len(all_rows)
    finally:
        conn.close()

def build_chart_payload(columns, rows, label_col, value_col, chart_type):
    if chart_type not in {"bar", "line"} or label_col not in columns or value_col not in columns:
        return None
    li, vi = columns.index(label_col), columns.index(value_col)
    labels, values = [], []
    for r in rows[:MAX_CHART_ROWS]:
        try:
            num = float(str(r[vi] if r[vi] is not None else "").replace(",", "").strip())
        except ValueError:
            continue
        labels.append(str(r[li] if r[li] is not None else ""))
        values.append(num)
    return {"type": chart_type, "label": f"{value_col} per {label_col}", "labels": labels, "values": values} if labels else None

@app.route("/", methods=["GET", "POST"])
def index():
    db_path = get_session_db_path()
    schema = list_tables_and_columns(db_path) if db_path else {}
    tables = list(schema.keys())
    active_table = session.get("active_table")
    if active_table not in schema:
        active_table = tables[0] if tables else None
    default_sql = f'SELECT * FROM "{active_table}"' if active_table else "SELECT 1"
    sql = session.get("last_sql", default_sql)
    page = request.args.get("page", 1, type=int)
    chart_type = request.args.get("chart_type", session.get("chart_type", "bar"))
    label_col = request.args.get("label_col", session.get("label_col", ""))
    value_col = request.args.get("value_col", session.get("value_col", ""))

    if request.method == "POST":
        action = request.form.get("action", "query")
        if action == "upload":
            files = [f for f in request.files.getlist("csv_files") if f and f.filename and allowed_file(f.filename)]
            delim = request.form.get("delimiter", ",")
            if delim not in {",", ";", "\t"}:
                delim = ","
            if not files:
                flash("Pilih minimal satu file .csv yang valid.", "error")
                return redirect(url_for("index"))
            target_db = get_or_create_db_path()
            loaded = []
            try:
                for f in files:
                    t_name, _, cnt = load_csv_to_table(target_db, f.filename, f.read(), delimiter=delim)
                    loaded.append(f"{t_name} ({cnt} baris)")
                    active_table = t_name
                session["active_table"] = active_table
                session["last_sql"] = f'SELECT * FROM "{active_table}"'
                flash("Berhasil memuat: " + ", ".join(loaded), "success")
            except Exception as exc:
                flash(f"Gagal memproses CSV: {exc}", "error")
            return redirect(url_for("index"))
        if action == "select_table":
            chosen = request.form.get("table_name")
            if chosen in schema:
                session["active_table"] = chosen
                session["last_sql"] = f'SELECT * FROM "{chosen}"'
            return redirect(url_for("index", page=1))
        if action == "query":
            cand = request.form.get("sql", default_sql)
            ok, reason = validate_sql_read_only(cand)
            if not ok:
                flash(reason, "error")
                return redirect(url_for("index"))
            session["last_sql"] = cand.strip()
            session["chart_type"] = request.form.get("chart_type", "bar")
            session["label_col"] = request.form.get("label_col", "")
            session["value_col"] = request.form.get("value_col", "")
            return redirect(url_for("index", page=1))

    columns, rows, total_rows, error_msg = [], [], 0, None
    if db_path and tables:
        ok, reason = validate_sql_read_only(sql)
        if not ok:
            error_msg = reason
        else:
            try:
                columns, rows, total_rows = execute_paginated_query(db_path, sql, page=page)
            except Exception as exc:
                error_msg = f"SQL Error: {exc}"
    if columns:
        if label_col not in columns:
            label_col = columns[0]
        if value_col not in columns:
            value_col = columns[-1]
    chart_data = build_chart_payload(columns, rows, label_col, value_col, chart_type) if rows else None
    total_pages = max(1, (total_rows + MAX_ROWS_PER_PAGE - 1) // MAX_ROWS_PER_PAGE) if total_rows else 1
    presets = []
    if active_table:
        cols = schema.get(active_table, [])
        presets.append(("Semua data", f'SELECT * FROM "{active_table}"'))
        presets.append(("Jumlah baris", f'SELECT COUNT(*) AS total_baris FROM "{active_table}"'))
        if len(cols) >= 2:
            presets.append(("Group count", f'SELECT "{cols[0]}", COUNT(*) AS total FROM "{active_table}" GROUP BY "{cols[0]}" ORDER BY total DESC'))
    return render_template(
        "index.html", has_db=bool(db_path and tables), schema=schema, tables=tables,
        active_table=active_table, presets=presets, sql=sql, columns=columns, rows=rows,
        page=page, total_pages=total_pages, total_rows=total_rows, error_msg=error_msg,
        chart_type=chart_type, label_col=label_col, value_col=value_col, chart_data=chart_data,
    )

@app.route("/export")
def export_csv():
    db_path = get_session_db_path()
    if not db_path:
        flash("Belum ada dataset aktif untuk diekspor.", "error")
        return redirect(url_for("index"))
    sql = session.get("last_sql", "SELECT 1")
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
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".csv", dir=UPLOAD_DIR)
    tmp.write(buf.getvalue().encode("utf-8-sig"))
    tmp.close()

    @after_this_request
    def cleanup(response):
        try:
            if os.path.exists(tmp.name):
                os.remove(tmp.name)
        except OSError:
            pass
        return response

    return send_file(tmp.name, mimetype="text/csv", as_attachment=True, download_name="query_result.csv")

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
