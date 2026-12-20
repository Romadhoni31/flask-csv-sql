# Flask CSV & SQL Analyzer

Aplikasi web ringan berbasis Flask untuk mengunggah satu atau beberapa file CSV ke SQLite, menjalankan query SQL read-only, melihat hasil dengan pagination, membuat grafik bar/line, dan mengekspor hasil ke CSV.

## Fitur
- Multi-table CSV upload (delimiter `,`, `;`, dan tab)
- Validasi SQL read-only (`SELECT`, `WITH`, `PRAGMA`)
- Pagination 50 baris per halaman
- Preset query cepat + Chart.js (bar/line)
- Export CSV (`query_result.csv`) + cleanup file temporer otomatis
- Dark / light mode ringan

## Menjalankan di Termux
1. `pkg update && pkg upgrade -y && pkg install -y python git`
2. `git clone <URL_REPO_KAMU> && cd flask-csv-sql`
3. `python -m venv .venv && source .venv/bin/activate`
4. `pip install -r requirements.txt && python app.py`
5. Buka `[http://127.0.0.1:5000](http://127.0.0.1:5000)`

## Menjalankan Unit Test
`python -m unittest discover -s tests -v`
