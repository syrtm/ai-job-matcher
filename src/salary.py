"""Başvuru formlarındaki "Salary expectations" sorusu için konuma göre hazır cevap.

Rakamlar giriş seviyesi analist/ürün/veri rolleri için brüt yıllık tahmindir (2026-11 tahmini, kaynakla doğrulanmadı).
Büyük banka/danışmanlık ilanlarında üst uca yakın, start-up'larda alt uca yakın kalınmalı.
Türkiye: data/profile.json → salary_tr (adayın kendi kararı; repoda rakam tutulmaz).
"""
import re
from pathlib import Path

from src.profile import SALARY_TR

JOBS = Path(__file__).resolve().parent.parent / "jobs"

# (desen, para birimi sembolü, alt, üst) — brüt yıllık. İlk eşleşen kazanır; şehir satırları ülkeden önce.
TABLE = [
    (r"lisbo", "€", 21000, 25000), (r"portugal", "€", 18000, 22000),
    (r"madrid|barcelona", "€", 28000, 33000), (r"spain", "€", 25000, 30000),
    (r"dublin", "€", 38000, 44000), (r"ireland", "€", 34000, 40000),
    (r"london", "£", 32000, 38000), (r"united kingdom|england|scotland|wales", "£", 27000, 32000),
    (r"munich|münchen|frankfurt", "€", 50000, 56000), (r"germany|deutschland", "€", 46000, 52000),
    (r"amsterdam", "€", 42000, 48000), (r"netherlands", "€", 38000, 44000),
    (r"paris|île-de-france|ile-de-france", "€", 38000, 43000), (r"france", "€", 33000, 38000),
    (r"milan", "€", 30000, 34000), (r"italy", "€", 27000, 31000),
    (r"luxembourg", "€", 50000, 56000), (r"belgium|brussels", "€", 40000, 45000),
    (r"austria|vienna", "€", 45000, 50000), (r"finland|helsinki", "€", 42000, 46000),
    (r"sweden", "SEK ", 420000, 480000), (r"denmark", "DKK ", 420000, 480000), (r"norway", "NOK ", 520000, 580000),
    (r"switzerland|zurich|zürich|geneva", "CHF ", 85000, 95000),
    (r"hungary|budapest", "HUF ", 7200000, 8400000), (r"romania|bucharest", "RON ", 72000, 90000),
    (r"greece|athens", "€", 16000, 20000), (r"estonia|tallinn", "€", 24000, 30000),
    (r"lithuania|vilnius|latvia|riga", "€", 20000, 26000), (r"slovakia|bratislava", "€", 18000, 22000),
    (r"croatia|zagreb", "€", 16000, 20000), (r"serbia|belgrade", "€", 12000, 16000),
    (r"czech|prague", "CZK ", 600000, 720000), (r"poland|warsaw|krak|cracow|wroc", "PLN ", 96000, 120000),
]
TR = re.compile(r"türkiye|turkey|istanbul|İstanbul|ankara|izmir|bursa|manisa|kocaeli", re.I)


def _fmt(sym: str, n: int) -> str:
    return f"{sym}{n:,}"


def location_of(slug: str) -> str:
    """jobs/<slug>.txt 2. satırındaki 'Şirket — Rol (Konum)' kısmından konumu alır."""
    f = JOBS / f"{slug}.txt"
    if not slug or not f.exists():
        return ""
    lines = f.read_text(encoding="utf-8").splitlines()
    m = re.search(r"\(([^()]*)\)\s*$", lines[1] if len(lines) > 1 else "")
    return m.group(1) if m else ""


def is_turkish(slug: str) -> bool:
    """İlan metni Türkçe mi? (Türkçe karakter/kelime yoğunluğuna bakar.)"""
    f = JOBS / f"{slug}.txt"
    if not slug or not f.exists():
        return False
    t = f.read_text(encoding="utf-8")[:4000].lower()
    return len(re.findall(r"[çğışöü]|\b(ve|için|ile|olan|bir)\b", t)) > 40


def expectation(location: str, market: str = "", turkish: bool | None = None) -> dict | None:
    loc = location or ""
    if TR.search(loc) or (not loc and market == "TR"):
        if not SALARY_TR:
            return None
        # 2026-11-18: Global pazar ya da İngilizce ilan → cevap İngilizce.
        tr_lang = turkish if turkish is not None else market != "Global"
        d = dict(SALARY_TR)
        if not tr_lang or market == "Global":
            d["text"] = d["text_en"]
        return d
    for pat, sym, lo, hi in TABLE:
        if re.search(pat, loc, re.I):
            mid = round((lo + hi) / 2, -3)
            return {"label": f"{_fmt(sym, lo)}–{_fmt(sym, hi)} brüt/yıl",
                    "text": f"{_fmt(sym, lo)} – {_fmt(sym, hi)} gross per year, negotiable depending on the overall package.",
                    "number": str(int(mid)), "note": f"Konum: {loc}. Tahmini giriş seviyesi bandı."}
    return None
