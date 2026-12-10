"""İş arama aracının dosyalarını DuckDB'deki `raw` şemasına yükler (Extract + Load; dönüştürme dbt'de).

Çalıştır:  python warehouse/load_raw.py   (dbt-duckdb kurulu bir ortamda)
Çıktı:     warehouse/jobmatcher.duckdb  (raw.applications, raw.candidates, raw.daily_scans,
           raw.eliminations, raw.ats_scores, raw.seen_jobs)

Kural: burada iş mantığı YOK. Veriyi olduğu gibi, yalnızca tabloya sığacak kadar düzleştirip yükler;
temizlik, tip dönüşümü ve iş kuralları dbt modellerinde yapılır. Her çalıştırma tabloları baştan yazar.
"""
import csv
import glob
import json
import os
from datetime import datetime
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
DB = Path(__file__).resolve().parent / "jobmatcher.duckdb"


def _rows_applications():
    with open(ROOT / "data" / "basvurular.csv", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f, delimiter=";"))


def _rows_daily():
    cands, scans, elims = [], [], []
    for path in sorted(glob.glob(str(ROOT / "outputs" / "daily" / "*" / "candidates.json"))):
        day = Path(path).parent.name
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        li = d.get("linkedin") or {}
        scans.append({
            "scan_date": day,
            "scanned_json": json.dumps(d.get("scanned") or {}, ensure_ascii=False),
            "new_by_source_json": json.dumps(d.get("new_by_source") or {}, ensure_ascii=False),
            "new_total": d.get("new"),
            "linkedin_requests": li.get("istek"),
            "linkedin_429": li.get("429"),
            "linkedin_skipped": li.get("atlanan"),
            "linkedin_timed_out": li.get("sure_doldu"),
            "linkedin_unread": li.get("detay_okunamayan"),
        })
        for reason, n in (d.get("eliminated") or {}).items():
            elims.append({"scan_date": day, "reason": reason, "n": n})
        for c in d.get("candidates") or []:
            cands.append({
                "scan_date": day,
                "slug": c.get("slug"),
                "url": c.get("url"),
                "company": c.get("company"),
                "title": c.get("title"),
                "location": c.get("location"),
                "listed": c.get("listed"),
                "market": c.get("market"),
                "visa": c.get("visa"),
                "applicants": c.get("applicants"),
                "required_years": c.get("required_years"),
                "seniority": c.get("seniority"),
                "source": c.get("source"),
                "relevance": c.get("relevance"),
                "description_len": len(c.get("description") or ""),
            })
    return cands, scans, elims


def _rows_ats():
    out = []
    for path in glob.glob(str(ROOT / "outputs" / "cv" / "*.score.json")) + glob.glob(str(ROOT / "outputs" / "cv" / "*" / "*.score.json")):
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        stem = Path(path).name.removeprefix("Selay_Yirtimci_CV_").removesuffix(".score.json")
        out.append({
            "cv_stem": stem,
            "score": d.get("score"),
            "base_score": d.get("base"),
            "missing_json": json.dumps(d.get("missing") or [], ensure_ascii=False),
            "file_mtime": datetime.fromtimestamp(os.path.getmtime(path)).isoformat(timespec="seconds"),
        })
    return out


def _rows_seen():
    d = json.loads((ROOT / "data" / "seen_jobs.json").read_text(encoding="utf-8"))
    return [{"job_id": k, "first_seen": v} for k, v in d.items()]


def _load(con, table: str, rows: list[dict]) -> None:
    con.execute(f"DROP TABLE IF EXISTS raw.{table}")
    if not rows:
        print(f"raw.{table}: 0 satır (atlandı)")
        return
    tmp = DB.parent / f"_{table}.json"
    tmp.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    # Ham katmanda her şey metin: tip kararları staging modelinde verilir.
    cols = ", ".join(f"'{k}': 'VARCHAR'" for k in rows[0])
    con.execute(f"CREATE TABLE raw.{table} AS SELECT * FROM read_json('{tmp.as_posix()}', columns={{{cols}}})")
    tmp.unlink()
    print(f"raw.{table}: {len(rows)} satır")


def main() -> None:
    con = duckdb.connect(str(DB))
    con.execute("CREATE SCHEMA IF NOT EXISTS raw")
    cands, scans, elims = _rows_daily()
    _load(con, "applications", _rows_applications())
    _load(con, "candidates", cands)
    _load(con, "daily_scans", scans)
    _load(con, "eliminations", elims)
    _load(con, "ats_scores", _rows_ats())
    _load(con, "seen_jobs", _rows_seen())
    con.close()


if __name__ == "__main__":
    main()
