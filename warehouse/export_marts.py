"""Mart tablolarını Power BI için CSV'ye aktarır (warehouse/exports/*.csv; repoya girmez).

Çalıştır (dbt build'den sonra):  python warehouse/export_marts.py
"""
from pathlib import Path

import duckdb

HERE = Path(__file__).resolve().parent
OUT = HERE / "exports"
TABLES = ["fct_applications", "mart_channel_funnel", "mart_missing_keywords", "mart_scan_health"]


def main() -> None:
    OUT.mkdir(exist_ok=True)
    con = duckdb.connect(str(HERE / "jobmatcher.duckdb"), read_only=True)
    for t in TABLES:
        path = (OUT / f"{t}.csv").as_posix()
        # UTF-8 + başlık satırı; Power BI "Metin/CSV" bağlayıcısı doğrudan okur
        con.execute(f"COPY (SELECT * FROM main_marts.{t}) TO '{path}' (HEADER, DELIMITER ',')")
        n = con.execute(f"SELECT count(*) FROM main_marts.{t}").fetchone()[0]
        print(f"{t}.csv: {n} satır")
    con.close()


if __name__ == "__main__":
    main()
