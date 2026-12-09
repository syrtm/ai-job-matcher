"""Ön yazı: kontrol ve CV tasarımıyla PDF.

Metin adayın ağzından, doğal tonda yazılır (outputs/cv/<slug>_letter.md). Rakamlar
cv_ground_truth.json'da olmalı. Yapay zekâ kokan kalıplar uyarı olarak raporlanır.
"""
import re
from html import escape
from pathlib import Path

from src import render_cv as rc
from src.profile import ENGLISH_PROOF
from src.tailor import NUM, _evidence_text, _norm_num

CLICHES = [
    "thrilled", "excited to apply", "passionate", "leverage", "synergy", "dynamic", "fast-paced environment",
    "i am writing to express", "perfect fit", "dream job", "proven track record", "esteemed", "delve",
    "tapestry", "landscape", "cutting-edge", "game-changer", "—",
]


def check(text: str, cv: dict) -> tuple[list[str], list[str]]:
    """(engelleyen sorunlar, üslup uyarıları)"""
    issues, warnings = [], []
    evidence = {_norm_num(n) for n in NUM.findall(_evidence_text(cv))}
    for n in sorted({_norm_num(n) for n in NUM.findall(text)} - evidence):
        issues.append(f"'{n}' rakamı CV verisinde yok")
    low = text.casefold()
    if ENGLISH_PROOF and re.search(r"\b(c1|c2)\b", low):
        issues.append(f"İngilizce seviyesi C1/C2 yazılamaz; kanıt '{ENGLISH_PROOF}'")
    words = len(text.split())
    if not 150 <= words <= 280:
        warnings.append(f"{words} kelime; 150-280 arası önerilir")
    warnings += [f"kalıp ifade: '{c}'" for c in CLICHES if c in low]
    return issues, warnings


def build_document(cv: dict, text: str, photo: bool = False) -> str:
    css = rc.CSS.replace("{A}", rc.ACCENT).replace("{F}", (rc.ASSETS / "fonts").as_uri())
    css += ".letter{margin-top:18pt;font-size:11pt;line-height:1.35}.letter p{margin-bottom:10pt}"
    paras = "".join(f"<p>{escape(p.strip()).replace(chr(10), '<br>')}</p>"
                    for p in re.split(r"\n\s*\n", text.strip()) if p.strip())
    body = rc._header(cv, photo) + f'<div class="letter">{paras}</div>'
    title = escape(cv["kisisel"]["ad_soyad"]) + " – Cover Letter"
    return f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{title}</title><style>{css}</style></head><body>{body}</body></html>'


def render(cv: dict, text: str, out_dir: Path, stem: str) -> Path:
    (out_dir / f"{stem}.txt").write_text(text.strip() + "\n", encoding="utf-8")
    return rc.render(build_document(cv, text), out_dir, stem)
