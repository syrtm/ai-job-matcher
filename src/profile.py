"""Adaya özgü ayarlar: dosya adı kökü, mezun olunan okul, dil kanıtı, maaş beklentisi.

Kişisel değerler data/profile.json'da tutulur ve repoya girmez; yoksa data/profile.example.json okunur.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load() -> dict:
    for name in ("profile.json", "profile.example.json"):
        p = ROOT / "data" / name
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
    return {}


P = _load()
NAME_STEM: str = P.get("file_stem", "Candidate")          # ör. Ada_Yilmaz → Ada_Yilmaz_CV_<ilan>.pdf
ALUMNI_SCHOOL: str = P.get("alumni_school", "")           # LinkedIn'de mezun araması için okul adı
ENGLISH_PROOF: str = P.get("english_proof", "")           # ör. "IELTS 6.0"; boşsa dil seviyesi kontrolü yapılmaz
SALARY_TR: dict | None = P.get("salary_tr")               # Türkiye ilanları için hazır maaş cevabı
