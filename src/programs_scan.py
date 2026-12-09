"""Yeni mezun kanalları: işe alım yarışmaları (hiring challenge/day) ve yetenek programları.

Kaynaklar: Coderspace etkinlikleri, Youthall yetenek programları, Techcareer hiring challenge.
Detay sayfasından son başvuru tarihi ve durum okunur. Bir program ilk görüldüğünde ve
durumu "açık"a döndüğünde raporlanır (data/seen_programs.json).
"""
import html
import json
import re
import urllib.request
from datetime import date
from pathlib import Path

SEEN = Path(__file__).resolve().parent.parent / "data" / "seen_programs.json"
SOURCES = [
    ("Coderspace", "https://coderspace.io/etkinlikler", r'href="(/etkinlikler/[a-z0-9\-]{6,}/)"', "https://coderspace.io"),
    ("Youthall", "https://www.youthall.com/tr/talent-programs/", r'href="(/tr/yetenek-programlari/[a-z0-9\-]+)"', "https://www.youthall.com"),
    ("Techcareer", "https://www.techcareer.net/hiring-challenge", r'href="(/hiring-challenge/[a-z0-9\-]+)"', "https://www.techcareer.net"),
    # 2026-11-16: şirket destekli bootcamp'ler (ör. Vodafone Şebeke Operasyonları) ayrı sayfada; hiç taranmıyordu.
    ("Techcareer Bootcamp", "https://www.techcareer.net/bootcamp", r'href="(/bootcamp/[a-z0-9\-]+)"', "https://www.techcareer.net"),
]
GENERIC = re.compile(r"/etkinlikler/(bootcamp|hackathon|hiring-challenge|meet-up)/$")
MONTHS = {m: i + 1 for i, m in enumerate(
    ["ocak", "şubat", "mart", "nisan", "mayıs", "haziran", "temmuz", "ağustos", "eylül", "ekim", "kasım", "aralık"])}
DEADLINE = re.compile(r"son başvuru(?: tarihi)?\s*:?\s*(\d{1,2})\s+([a-zçğıöşü]+)\s+(\d{4})", re.I)
# Başlıkta işe alım sinyali olmalı; öğrenci yaz/kış stajları, satış okulları ve paneller elenir.
RELEVANT = re.compile(r"hiring|talent|yetenek|graduate|mezun|trainee|yönetici adayı|uzun dönem staj|long[- ]term intern"
                      r"|challenge|datathon|kariyer|bootcamp", re.I)
EXCLUDE = re.compile(r"yaz staj|yaz dönemi|summer|winter|kış|satış okulu|panel|zirve|summit|talks|meet-?up|moda", re.I)


def _get(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    return urllib.request.urlopen(req, timeout=25).read().decode("utf-8", "ignore")


def _text(body: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<script.*?</script>|<style.*?</style>|<[^>]+>", " ", body, flags=re.S)))


def _status(text: str, today: date) -> tuple[str, str | None]:
    low = text.casefold()
    m = DEADLINE.search(low)
    deadline = None
    if m and m.group(2) in MONTHS:
        deadline = date(int(m.group(3)), MONTHS[m.group(2)], int(m.group(1)))
    if "henüz başlamadı" in low:
        return "yakında", None
    if "başvurular kapandı" in low or "başvuru süresi doldu" in low or (deadline and deadline < today):
        return "kapalı", deadline.isoformat() if deadline else None
    if deadline:
        return "açık", deadline.isoformat()
    return "belirsiz", None


def scan(today: date | None = None) -> tuple[list[dict], list[str]]:
    today = today or date.today()
    seen = json.loads(SEEN.read_text(encoding="utf-8")) if SEEN.exists() else {}
    report, errors = [], []
    for source, list_url, pattern, base in SOURCES:
        try:
            links = sorted(set(re.findall(pattern, _get(list_url))))
        except Exception as e:
            errors.append(f"{source}: {e}")
            continue
        for path in links:
            if GENERIC.search(path):
                continue
            url = base + path
            prev = seen.get(url)
            if prev in ("kapalı", "raporlandı-açık"):
                continue
            try:
                body = _get(url)
            except Exception as e:
                errors.append(f"{url}: {e}")
                continue
            text = _text(body)
            title = _text(re.search(r"<h1[^>]*>(.*?)</h1>", body, re.S).group(1)).strip() if "<h1" in body else path
            status, deadline = _status(text, today)
            if status == "kapalı" or not RELEVANT.search(title) or EXCLUDE.search(title):
                seen[url] = "kapalı"
                continue
            # Açık olan bir kez, "yakında"/"belirsiz" olan ilk görüldüğünde raporlanır; açılınca tekrar raporlanır.
            if status == "açık" or prev is None:
                report.append({"source": source, "title": title[:140], "url": url, "status": status, "deadline": deadline})
            seen[url] = "raporlandı-açık" if status == "açık" else status
    SEEN.write_text(json.dumps(seen, ensure_ascii=False, indent=0), encoding="utf-8")
    return sorted(report, key=lambda r: (r["status"] != "açık", r["deadline"] or "9999")), errors
