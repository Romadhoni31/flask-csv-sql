import io
import unittest
import app as app_module


class FlaskCsvSqlTestCase(unittest.TestCase):
    def setUp(self):
        app_module.app.config["TESTING"] = True
        self.client = app_module.app.test_client()

    def test_index_loads(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)

    def test_rejects_write_sql(self):
        ok, _ = app_module.validate_sql_read_only("DROP TABLE data")
        self.assertFalse(ok)
        ok2, _ = app_module.validate_sql_read_only("SELECT 1; DELETE FROM data")
        self.assertFalse(ok2)

    def test_multi_table_upload_query_and_export(self):
        csv_a = b"kategori,qty\nGudang,20\nOperasional,5\n"
        csv_b = b"item,harga\nKardus,4500\n"
        resp = self.client.post(
            "/",
            data={
                "action": "upload",
                "delimiter": ",",
                "csv_files": [
                    (io.BytesIO(csv_a), "stok.csv"),
                    (io.BytesIO(csv_b), "harga.csv"),
                ],
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"stok", resp.data)
        self.assertIn(b"harga", resp.data)

        q_resp = self.client.post(
            "/",
            data={"action": "query", "sql": 'SELECT kategori, qty FROM "stok"'},
            follow_redirects=True,
        )
        self.assertEqual(q_resp.status_code, 200)
        self.assertIn(b"Gudang", q_resp.data)

        exp_resp = self.client.get("/export")
        self.assertEqual(exp_resp.status_code, 200)
        self.assertIn(b"kategori,qty", exp_resp.data)


if __name__ == "__main__":
    unittest.main()
