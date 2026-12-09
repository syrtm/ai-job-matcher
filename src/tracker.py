"""Başvuru takip tablosu: data/basvurular.csv (Excel'de açılır; ayraç ';', UTF-8 BOM).

Durumlar: hazırlandı → başvuruldu → dönüş → mülakat → teklif | red | vazgeçildi | kapandı (ilan başvuruya kapanmış)
"""
import csv
import re
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "data" / "basvurular.csv"
PREP_DIR = ROOT / "outputs" / "prep"
COLUMNS = ["id", "hazirlanma", "sirket", "rol", "link", "pazar", "kaynak", "cv", "on_yazi",
           "durum", "basvuru_tarihi", "son_guncelleme", "notlar", "slug", "ats"]
STATUSES = ["hazırlandı", "başvuruldu", "dönüş", "mülakat", "teklif", "red", "vazgeçildi", "kapandı"]
FOLLOWUP_DAYS = 6
# 2026-11-18 kullanıcı kararı: ilk iş/staj başladıktan sonra "güçlü mod":
# günde en fazla 5 paket, ATS eşiği 75, sözleşmeli/geçici roller elenir, her günün en güçlü 2 paketi için mesaj zorunlu.
STRONG_MODE_FROM = date(2026, 12, 1)
STRONG_MIN_ATS = 75
# 2026-12-07 kullanıcı kararı ("puan çok yakınsa tabana azıcık düşürebilirsin"): eşiğe 3 puan veya daha az
# kalan ilan (güçlü modda 72-74) yine paketlenir; raporda "eşiğe yakın (ATS X)" notu düşülür.
NEAR_MISS_TOLERANCE = 3


def strong_mode(today: date | None = None) -> bool:
    return (today or date.today()) >= STRONG_MODE_FROM


def load() -> list[dict]:
    if not FILE.exists():
        return []
    with FILE.open(encoding="utf-8-sig", newline="") as f:
        rows = [{c: (r.get(c) or "").strip() for c in COLUMNS} for r in csv.DictReader(f, delimiter=";")]
    for r in rows:
        for c in ("hazirlanma", "basvuru_tarihi", "son_guncelleme"):
            r[c] = _iso(r[c])
        # Excel'de sadece başvuru tarihi girildiyse başvurulmuş say.
        if r["basvuru_tarihi"] and r["durum"] in ("", "hazırlandı"):
            r["durum"] = "başvuruldu"
    return rows


def _iso(value: str) -> str:
    """Excel'in Türkçe tarih biçimlerini (3.11.2026, 03/11/2026) ISO'ya çevirir."""
    m = re.fullmatch(r"(\d{1,2})[./](\d{1,2})[./](\d{4})", value)
    return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}" if m else value


def save(rows: list[dict]) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    with FILE.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


# 2026-11-12 kullanıcı kararı: uyarlanmış CV'nin ATS puanı bunun altındaysa ilan "zayıf uyum" sayılır ve
# günlük görev paketlemez (<şirket> 50, <şirket> 52 gibi). Kullanıcının kendi eklediği ilanlar
# (kuyruk) için zayif_ok=True ile yine eklenebilir.
MIN_ATS = 65


# 2026-12-03: <şirket> "New Graduates 2027: Manufacturing Manager" paketlendi; oysa aynı programa IT Manager rolüyle
# zaten başvurulmuş ve online sınav çözülmüştü (şirket adı kısaltma ve açık ad olarak farklı yazılıydı).
PROGRAM_TITLE = re.compile(r"new grad|graduate|management trainee|MT|yeni mezun|genç yetenek|"
                           r"yönetici adayı|early career|talent program", re.I)
_LEGAL = {"as", "a", "ş", "inc", "ltd", "şti", "llc", "gmbh", "group", "grup", "holding", "san", "tic",
          "ve", "and", "the", "co", "company", "türkiye", "turkey", "nasdaq", "heps"}


def _company_keys(name: str) -> set[str]:
    """Şirket adı karşılaştırma anahtarları: tam ad (harf/rakam) ve baş harfler ("Acme & Beta" → "ab" = "A&B")."""
    words = [w for w in re.findall(r"[0-9a-zçğıöşü]+", name.lower()) if w not in _LEGAL]
    keys = {"".join(words)} if words else set()
    if len(words) >= 2:
        keys.add("".join(w[0] for w in words))
    return {k for k in keys if len(k) >= 2}


def _full_key(name: str) -> str:
    return "".join(w for w in re.findall(r"[0-9a-zçğıöşü]+", name.lower()) if w not in _LEGAL)


def same_company(a: str, b: str) -> bool:
    ka, kb = _company_keys(a), _company_keys(b)
    # 2026-12-04: iki çok kelimeli adın baş harfleri tek başına eşleşme sayılmaz (iki farklı "M... S..." şirketi
    # "ms" anahtarıyla eşleşiyordu). Baş harf yalnızca diğerinin tam adına eşitse eşleşir (A&B ↔ Acme & Beta).
    fa, fb = _full_key(a), _full_key(b)
    if fa and fa == fb or fa in kb or fb in ka:
        return True
    full_a, full_b = "".join(sorted(ka, key=len)[-1:]), "".join(sorted(kb, key=len)[-1:])
    return len(full_a) >= 4 and len(full_b) >= 4 and (full_a.startswith(full_b) or full_b.startswith(full_a))


def previous_applications(sirket: str, days: int = 180, today: date | None = None) -> list[dict]:
    """Aynı şirkete son `days` günde yapılmış (hazırlandı/kapandı/vazgeçildi hariç) başvurular."""
    since = ((today or date.today()) - timedelta(days=days)).isoformat()
    return [r for r in load() if r["durum"] not in ("hazırlandı", "kapandı", "vazgeçildi")
            and same_company(r["sirket"], sirket) and (r["basvuru_tarihi"] or r["hazirlanma"]) >= since]


MAX_ACTIVE_PER_COMPANY = 2
ACTIVE_WINDOW_DAYS = 30


def active_applications(sirket: str, days: int = ACTIVE_WINDOW_DAYS, today: date | None = None) -> list[dict]:
    """Aynı şirkette son `days` günde hazırlanmış ya da süreci süren başvurular (red/kapandı/vazgeçildi hariç)."""
    since = ((today or date.today()) - timedelta(days=days)).isoformat()
    return [r for r in load() if r["durum"] in ("hazırlandı", "başvuruldu", "dönüş", "mülakat", "teklif")
            and same_company(r["sirket"], sirket) and (r["basvuru_tarihi"] or r["hazirlanma"]) >= since]


def min_ats() -> int:
    """Paketleme için geçerli ATS tabanı (eşik eksi yakınlık toleransı)."""
    return (STRONG_MIN_ATS if strong_mode() else MIN_ATS) - NEAR_MISS_TOLERANCE


def add(zayif_ok: bool = False, tekrar_ok: bool = False, **entry) -> str:
    """tekrar_ok=False iken iki durumu reddeder: aynı şirketin yeni mezun/MT programına daha önce başvurulduysa
    (program başvurusu ve sınavı tektir) ve şirkette son 30 günde 2 aktif başvuru varsa. Kullanıcının kuyruğa
    kendisinin eklediği ilanlarda ya da açıkça istediğinde True."""
    prev = [r for r in previous_applications(entry.get("sirket", ""))
            if r["link"] != entry.get("link") and PROGRAM_TITLE.search(r["rol"])]
    if not tekrar_ok and prev and PROGRAM_TITLE.search(entry.get("rol", "")):
        r = prev[0]
        raise ValueError(f"MÜKERRER PROGRAM: {r['sirket']} '{r['rol']}' başvurusu {r['basvuru_tarihi'] or r['hazirlanma']} "
                         f"tarihinde yapılmış; aynı programa ikinci paket hazırlanmaz.")
    # 2026-12-03 kullanıcı kararı: <şirket>'ye 2 gün içinde 3. kadro paketi hazırlandı. Aynı şirkete son 30 günde
    # 2 aktif (hazırlandı/başvuruldu/dönüş/mülakat/teklif) başvuru varsa üçüncüsü paketlenmez.
    active = active_applications(entry.get("sirket", ""))
    active = [r for r in active if r["link"] != entry.get("link")]
    if not tekrar_ok and len(active) >= MAX_ACTIVE_PER_COMPANY:
        raise ValueError(f"ŞİRKET SINIRI: {entry.get('sirket')} için son {ACTIVE_WINDOW_DAYS} günde {len(active)} aktif "
                         f"başvuru var ({'; '.join(r['rol'] for r in active)}); üçüncü paket hazırlanmaz.")
    ats = str(entry.get("ats") or "").strip()
    floor = min_ats()
    if not zayif_ok and ats.isdigit() and int(ats) < floor:
        raise ValueError(f"ZAYIF UYUM: ATS {ats} < {floor}; paketlenmez. Kullanıcı istediyse zayif_ok=True ile ekle.")
    rows = load()
    if any(r["link"] == entry.get("link") for r in rows):
        return next(r["id"] for r in rows if r["link"] == entry.get("link"))
    entry = {c: "" for c in COLUMNS} | entry
    entry["id"] = entry["id"] or str(max([int(r["id"]) for r in rows] + [0]) + 1)
    entry["hazirlanma"] = entry["hazirlanma"] or date.today().isoformat()
    entry["durum"] = entry["durum"] or "hazırlandı"
    entry["son_guncelleme"] = date.today().isoformat()
    rows.append(entry)
    save(rows)
    return entry["id"]


def set_status(row_id: str, status: str, note: str = "") -> dict:
    if status not in STATUSES:
        raise ValueError(f"durum şunlardan biri olmalı: {', '.join(STATUSES)}")
    rows = load()
    row = next(r for r in rows if r["id"] == row_id)
    row["durum"] = status
    row["son_guncelleme"] = date.today().isoformat()
    if status == "başvuruldu" and not row["basvuru_tarihi"]:
        row["basvuru_tarihi"] = date.today().isoformat()
    if note:
        row["notlar"] = (row["notlar"] + " | " if row["notlar"] else "") + f"{date.today()}: {note}"
    save(rows)
    return row


def funnel(rows: list[dict] | None = None) -> dict[str, int]:
    rows = load() if rows is None else rows
    return {s: sum(r["durum"] == s for r in rows) for s in STATUSES}


def due_followups(today: date | None = None) -> list[dict]:
    cutoff = ((today or date.today()) - timedelta(days=FOLLOWUP_DAYS)).isoformat()
    return [r for r in load() if r["durum"] == "başvuruldu" and r["son_guncelleme"] <= cutoff]


def needs_prep() -> list[dict]:
    return [r for r in load() if r["durum"] == "mülakat" and not (PREP_DIR / f"{r['id']}.md").exists()]


# 2026-12-03 kullanıcı isteği: LinkedIn Premium'un "Mark this job as a top choice" hakkı ayda 3 tane.
# Günlük görev bu hakkı yalnızca gerçekten girilebilecek ilanlar için önerir; önerilen her ilan hakkı
# kullanılmış sayar (kullanıcı başka ilana harcamasın diye). Kayıt: data/top_choice.json
TOP_CHOICE_FILE = ROOT / "data" / "top_choice.json"
TOP_CHOICE_PER_MONTH = 3
TOP_CHOICE_MIN_ATS = 85


def _top_choice_load() -> list[dict]:
    import json
    return json.loads(TOP_CHOICE_FILE.read_text(encoding="utf-8")) if TOP_CHOICE_FILE.exists() else []


def top_choice_kalan(today: date | None = None) -> int:
    """Bu ay önerilebilecek top choice sayısı. Bütçe ayın başında tükenmesin diye kademeli açılır:
    ayın 1-10'u en fazla 1, 11-20'si toplam 2, 21'inden sonra toplam 3."""
    today = today or date.today()
    used = sum(1 for r in _top_choice_load() if r.get("ay") == today.strftime("%Y-%m"))
    cap = 1 if today.day <= 10 else 2 if today.day <= 20 else TOP_CHOICE_PER_MONTH
    return max(0, cap - used)


def top_choice_add(sirket: str, rol: str, link: str, slug: str, ats: int, neden: str,
                   today: date | None = None) -> dict:
    import json
    today = today or date.today()
    if int(ats) < TOP_CHOICE_MIN_ATS:
        raise ValueError(f"top choice için ATS {ats} < {TOP_CHOICE_MIN_ATS}")
    rows = _top_choice_load()
    if any(r["link"] == link for r in rows):
        raise ValueError("bu ilan zaten top choice önerildi")
    if top_choice_kalan(today) <= 0:
        raise ValueError("bu dönem için top choice hakkı kalmadı")
    entry = {"ay": today.strftime("%Y-%m"), "tarih": today.isoformat(), "sirket": sirket, "rol": rol,
             "link": link, "slug": slug, "ats": int(ats), "neden": neden}
    rows.append(entry)
    TOP_CHOICE_FILE.parent.mkdir(parents=True, exist_ok=True)
    TOP_CHOICE_FILE.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    return entry
