# Flask CSV & SQL Analyzer

Aplikasi web ringan berbasis Flask untuk mengunggah file CSV, menjalankan query SQL read-only (SQLite), melihat hasil dengan pagination, dan mengekspor hasil ke CSV.

## Menjalankan di Termux

```bash
pkg update && pkg upgrade -y
pkg install -y python git
git clone <URL_REPO_KAMU>
cd flask-csv-sql
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py

Buka browser HP ke http://127.0.0.1:5000.
