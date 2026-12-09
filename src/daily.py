"""Günlük ilan pipeline'ı: tara → ele → tekrarı at → detay oku → puanla → aday listesi.

Çıktı: outputs/daily/<tarih>/candidates.json ve her aday için jobs/<slug>.txt
(`main.py tailor jobs/<slug>.txt` bunu okur). Görülen ilanlar data/seen_jobs.json'da
tutulur; bir ilan yalnızca ilk görüldüğü gün raporlanır.
"""
import json
import os
import re
import urllib.parse
from dataclasses import asdict
from datetime import date
from pathlib import Path

from src import ats_scan, programs_scan, sources, tracker
from src import linkedin_scan as li
from src.profile import ALUMNI_SCHOOL

ROOT = Path(__file__).resolve().parent.parent
SEEN = ROOT / "data" / "seen_jobs.json"
# Detayı süre sınırı/429 yüzünden okunamayan LinkedIn ilanları; ertesi çalıştırmada ilk sırada okunur (2026-11-20:
# 703 yeni ilanın 412'si okunamamış ve kısa arama penceresi yüzünden bir daha gelmeme riski taşıyordu).
PENDING = ROOT / "data" / "li_pending.json"

# Profil uyumu için kaba sinyal: ilan metninde geçen aday becerileri.
PROFILE_TERMS = {
    3: ["product analyst", "product owner", "product manager", "product operations", "business analyst",
        "ai engineer", "automation", "llm", "data analyst", "data scientist", "business intelligence", "veri analisti", "generative ai", "new grad", "graduate", "entry level", "yeni mezun"],
    2: ["python", "sql", "rag", "agent", "n8n", "make.com", "prd", "kpi", "requirements", "process mapping",
        "agile", "scrum", "jira", "tableau", "data analysis", "analytics", "computer vision", "next.js", "react",
        "prompt", "chatbot", "e-commerce", "workflow", "pandas", "numpy", "power bi", "machine learning", "statistics", "etl"],
    1: ["cross-functional", "stakeholder", "dashboard", "eda", "api", "experiment", "a/b", "roadmap", "gemini"],
}


ROLE_TITLE = ats_scan.ROLE_TITLE
SENIOR_LABELS = {"Mid-Senior level", "Director", "Executive"}


# 2026-11-12 kullanıcı kararı: TR'de "2 yıl" şartı çoğu zaman profil tarifidir, kesin eleme değil. Yalnızca
# TR + junior tipi unvan + açıkça 2 yıl (niteliksel kıdem ifadesi 3 sayılır, buraya girmez) esnetme şeridine alınır.
# Seçimde ATS ≥ STRETCH_MIN_ATS ve günde en fazla STRETCH_PER_DAY kuralı SKILL.md'de uygulanır.
STRETCH_YEARS = 2
STRETCH_MIN_ATS = 72  # 75 - 3 puan yakınlık toleransı (2026-12-07 kullanıcı kararı)
STRETCH_PER_DAY = 2
STRETCH_TITLE = re.compile(r"junior|\bjr\b|associate|specialist|uzman|yardımcı|yardimci", re.I)


# 2026-11-21: <şirket> "Jr. Product Analyst" 3 yıl istediği için kaçtı. Unvanında açıkça Junior/Jr. yazan TR
# ilanında yıl şartı unvanla çelişiyor; 3 yıla kadar esnetme şeridine alınır (aynı ATS ve günlük sınır kuralları).
JUNIOR_TITLE = re.compile(r"junior|\bjr\b", re.I)
JUNIOR_STRETCH_YEARS = 3


def is_stretch(market: str, title: str, required_years: int | None, max_years: int) -> bool:
    if market != "TR" or required_years is None or required_years <= max_years:
        return False
    limit = JUNIOR_STRETCH_YEARS if JUNIOR_TITLE.search(title) else STRETCH_YEARS
    return required_years <= limit and bool(STRETCH_TITLE.search(title))


def experience_ok(p: li.Posting, max_years: int) -> bool:
    """Metinde açık yıl şartı varsa ona, yoksa LinkedIn kıdem etiketine bakar."""
    if p.required_years is not None:
        return p.required_years <= max_years or is_stretch(p.market, p.title, p.required_years, max_years)
    # 2026-11-27: Inkteo "Technical Product Owner / Project Manager" (metinde yıl yok) ilan verenin seçtiği
    # "Director" etiketi yüzünden elendi. TR'de etiket tek başına eleme nedeni değil; kıdemli unvanlar zaten
    # title_reject'te (SENIOR) düşüyor. Aday kidem_etiketi alanıyla işaretlenir.
    if p.market == "TR":
        return True
    return p.seniority not in SENIOR_LABELS


def refilter_pending(max_years: int = 1, log=print) -> int:
    """İşlenmemiş aday listelerini güncel deneyim ayıklayıcıyla yeniden süzer."""
    from src.evaluator import _required_years
    removed = 0
    for f in sorted((ROOT / "outputs" / "daily").glob("*/candidates.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        keep = []
        for c in d["candidates"]:
            c["required_years"] = _required_years(c.get("description") or "")
            if (not ROLE_TITLE.search(c["title"]) or ats_scan.SENIOR.search(c["title"]) or off_target(c["title"])
                    or (c.get("market") == "Global" and NON_EU_LOCATION.search(c.get("location", "")))):
                removed += 1
                log(f"  elendi (unvan): {c['company']} — {c['title']}")
            elif (c["required_years"] is not None and c["required_years"] > max_years
                  and not is_stretch(c.get("market", ""), c["title"], c["required_years"], max_years)):
                removed += 1
                log(f"  elendi ({c['required_years']} yıl): {c['company']} — {c['title']}")
            else:
                keep.append(c)
        d["eliminated"]["deneyim"] = d["eliminated"].get("deneyim", 0) + len(d["candidates"]) - len(keep)
        d["candidates"] = keep
        f.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    return removed


def _load_seen() -> dict:
    return json.loads(SEEN.read_text(encoding="utf-8")) if SEEN.exists() else {}


def _key(p: li.Posting) -> str:
    return p.id


def _dupe_key(p: li.Posting) -> str:
    return re.sub(r"\W+", "", f"{p.company}{p.title}".casefold())


def relevance(p: li.Posting) -> int:
    text = f"{p.title} {p.description}".casefold()
    return sum(w for w, terms in PROFILE_TERMS.items() for t in terms if t in text)


TEAM_WORDS = re.compile(r"product|data|analyt|\bai\b|machine learning|automation|engineer|business|growth", re.I)


def outreach_links(p: li.Posting) -> dict:
    """Ekip yöneticisi, recruiter ve okul mezunu aramaları için LinkedIn kişi arama linkleri."""
    team = (TEAM_WORDS.search(p.title) or re.search(r"\w+", p.title)).group(0)
    q = lambda kw: "https://www.linkedin.com/search/results/people/?" + urllib.parse.urlencode({"keywords": kw})
    return {
        "ekip_yoneticisi": q(f"{p.company} {team} manager"),
        "recruiter": q(f"{p.company} recruiter talent acquisition"),
        "okul_mezunu": q(f"{p.company} {ALUMNI_SCHOOL}"),
    }


def _slug(p: li.Posting) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", f"{p.company}-{p.title}".casefold()).strip("-")
    return f"{date.today():%Y%m%d}-{s[:60]}"


# 2026-11-18 kullanıcı kararı: "eu-unknown" (Avrupa, sponsorluk yazmıyor) çıkarıldı. Bu ilanlar formlarda çalışma izni
# sorusunda eleniyordu: 37 yurt dışı başvurudan 13 red, 0 mülakat; bugünkü 10 paketin 8'i bu türdendi.
GLOBAL_OK = ("sponsor", "conditional", "remote-worldwide", "remote-unknown")
# Güçlü modda (tracker.strong_mode) sözleşmeli/geçici roller elenir; "uzman yardımcısı" kalır (kullanıcı kararı).
CONTRACT_TITLE = re.compile(r"\(contract\)|contractor|fixed[- ]term|temporary|\btemp\b|freelance|part[- ]time|yarı zamanlı|sözleşmeli|geçici", re.I)
CONTRACT_DESC = re.compile(r"\b(initial|fixed[- ]term|temporary|\d+[- ]months?) contract\b|\bcontract (role|position|basis)\b|temporary (role|position)"
                           r"|freelance (role|position|basis)|part[- ]time (role|position)|sözleşmeli|proje bazlı", re.I)
# Kuzey/Güney Amerika lokasyonlu ilanlar: sponsorluk ifadesi genelde başka ülke içindir (ör. n8n → Almanya).
# \b şart: sınırsız "usa?" Brussels, Vilnius, Toulouse gibi Avrupa şehirlerini de eliyordu (2026-11-11).
NON_EU_LOCATION = re.compile(r"united states|\busa?\b|\bus (east|west)\b|canada|mexico|colombia|brazil|argentina|latam"
                             r"|california|new york|boston|texas|florida|washington|toronto|vancouver"
                             r"|,\s*(ca|ny|wa|va|tx|ma|mn|il|ga|co|nc|fl|nj|or|az|ut|pa|oh|md|mi)$", re.I)
# 2026-11-19: "remote-unknown" adaylar Hindistan, Vietnam, Avustralya, Çin, Malezya, BAE lokasyonlu geliyordu.
# Worldwide remote dışındaki yurt dışı ilanlarda Avrupa dışı lokasyon elenir. Kara liste: LinkedIn "Poznan Metropolitan
# Area" gibi ülkesiz lokasyonlar yazdığı için Avrupa beyaz listesi geçerli ilanları eliyordu.
NON_EUROPE_LOC = re.compile(
    r"india|bengaluru|bangalore|mumbai|gurugram|gurgaon|hyderabad|pune|chennai|noida|delhi|pakistan|lahore|karachi"
    r"|vietnam|hanoi|ho chi minh|china|shanghai|beijing|shenzhen|hong kong|taiwan|japan|tokyo|korea|seoul|singapore"
    r"|malaysia|kuala lumpur|indonesia|jakarta|philippines|manila|thailand|bangkok|australia|sydney|melbourne|brisbane"
    r"|new south wales|queensland|new zealand|auckland|emirates|\buae\b|dubai|abu dhabi|saudi|riyadh|jeddah|qatar|doha"
    r"|bahrain|kuwait|\boman\b|israel|tel aviv|egypt|cairo|nigeria|kenya|nairobi|south africa|cape town|johannesburg"
    r"|morocco|asia only|apac|asia pacific", re.I)
# "junior"/"graduate" ROLE_TITLE'ı geçiren hedef dışı meslekler (2026-11-19: Junior AR Accountant, Junior Go Backend
# Developer, Junior Mechatronics Engineer, Junior CMMS Engineer aday oldu). Unvanda çekirdek rol terimi varsa elenmez.
OFF_TARGET_TITLE = re.compile(
    r"account(ant|ing)|muhasebe|backend|back-end|frontend|front-end|full[- ]?stack|software (developer|engineer)|developer"
    r"|mechatronic|mechanical|electrical|instrumentation|cmms|civil|hardware|embedded|devops|network|security engineer"
    r"|creative|designer|tasarım|marketing|pazarlama|sales|satış|recruit|legal|hukuk|nurse|medical|clinical|billing"
    r"|collections|logistics coordinator|warehouse", re.I)
CORE_ROLE = re.compile(r"product|ürün|analyst|analist|analiti|\bdata\b|veri|\bai\b|yapay zek|machine learning|\bml\b|llm|automation"
                       r"|otomasyon|business|intelligence|solutions|forward deployed|management trainee|yönetici adayı"
                       r"|raporlama|reporting|insight"
                       # 2026-11-30: "Satış Operasyon Uzmanı" (KPI/raporlama) "satış", "Junior Performance Marketing Specialist"
                       # (Meta/Google Ads kampanya analizi; <şirket> CPC/dönüşüm deneyimiyle örtüşür) "marketing" diye eleniyordu.
                       r"|sales operations|satış operasyon|performance marketing|performans pazarlama|growth marketing"
                       # 2026-11-30: Gemini'nin bulduğu Estée Lauder "Sales & Merchandise Planning MT" (MT = management trainee)
                       # "sales" diye, <şirket> "Monetization Specialist" (oyun KPI/A-B testi analizi) unvandan kaçıyordu.
                       r"|\bmt\b|monetization|monetizasyon"
                       # 2026-12-04 (kullanıcı kararı): sonunda işe alım vaat eden yeni mezun programları alanına bakılmadan
                       # değerlendirilir (ör. <şirket> Talent Camp - Cloud/Siber Güvenlik/Network).
                       r"|talent (camp|program)|gnçytnk|genç (yetenek|mühendis)|yeni mezun|new grad|graduate program|trainee program", re.I)


def off_target(title: str) -> bool:
    return bool(OFF_TARGET_TITLE.search(title)) and not CORE_ROLE.search(title)


def global_block(p: li.Posting) -> str | None:
    """Yurt dışı ilan için eleme nedeni (dil | lokasyon | vize) ya da None."""
    if li.needs_local_language(p.description or ""):
        return "dil"
    if NON_EU_LOCATION.search(p.location) or (p.visa != "remote-worldwide" and NON_EUROPE_LOC.search(p.location)):
        return "lokasyon"
    if p.visa not in GLOBAL_OK:
        return "vize"
    return None


# LinkedIn ilan ID'leri günde ~0.4M artar. ID'si en yeni görülen ilandan ~60 gün (24M) eski olup "yeni"
# görünen ilan aylardır açık/yeniden yayınlanmış demektir: kimseyi almadan sürekli açık duran "boş ilan" riski.
STALE_ID_GAP = 24_000_000


def _newest_linkedin_id() -> int:
    ids = [int(k) for k in _load_seen() if k.isdigit()]
    return max(ids) if ids else 0


def _applied_keys() -> list[str]:
    """Takipteki (başvurulmuş/hazırlanmış) ilanların şirket+rol anahtarları."""
    return [k for r in tracker.load() if len(k := re.sub(r"\W+", "", f"{r['sirket']}{r['rol']}".casefold())) >= 12]


def _already_applied(p: li.Posting, applied: list[str]) -> bool:
    # Aynı ilan farklı LinkedIn ID'siyle yeniden yayınlanabiliyor (2026-11-10: <şirket>, <şirket>
    # Graduate PM yeni ID'yle tekrar aday oldu). Anahtarlardan biri diğerinin başıysa ("... (m/f/x)") aynı ilan sayılır.
    k = _dupe_key(p)
    return any(k.startswith(a) or a.startswith(k) for a in applied)


# 2026-11-30 (KULLANICI İSTEĞİ: "bana uygun bütün ilanları bulmalısın"): kullanıcının gönderdiği 8 kaçan ilanın 4'ü
# yalnızca unvan kalıbı tutmadığı için okunmadan elenmişti (<şirket> "İK Dönüşüm Uzmanı", <şirket> "Satış Operasyon
# Uzmanı", <şirket> "Junior Performance Marketing", <şirket> daha önce). Unvan kalıplarını tek tek eklemek yerine TR'de
# geniş giriş seviyesi unvanlar da OKUNUR ve kararı ilan metni verir (content_fit). Ölçüm (2026-11-30, 21 geniş unvanlı TR
# ilanı + kaçanlar): eşik 9 → kaçanlardan <şirket> 21, <şirket> 16, <şirket> 23, <şirket> 9 geçer; geniş örneğin 4/21'i
# geçer (sekreter, emlak danışmanı, teknisyen 0 puan). Günde ~170-200 ek detay okuması, ~30 ek ham aday demektir.
TR_BROAD_TITLE = re.compile(
    r"uzman|specialist|analist|analyst|yardımcı|associate|junior|\bjr\b|asistan|assistant|koordinatör|coordinator|sorumlu"
    r"|danışman|consultant|executive|officer|planlama|planner|proje|project|dönüşüm|transformation|operasyon|operations"
    r"|mühendis|engineer|yetkili|trainee|aday|graduate|mezun|stratej|strategy|geliştirme|development|sistem|system"
    r"|dijital|digital|süreç|process|kalite|quality|controller|kontrol|planning|\bmt\b|monetization", re.I)
CONTENT_FIT_MIN = 9
_FIT_POS = {
    3: [r"\bkpi", r"süreç (analiz|iyileştir|geliştir|haritala|tasarım)", r"process (improvement|mapping|analysis)", r"iş analiz",
        r"business analy", r"gereksinim", r"requirement", r"kullanıcı hikâye|kullanıcı hikaye|user stor", r"kabul kriter|acceptance criteria",
        r"veri analiz", r"data analy", r"\bsql\b", r"power bi|tableau|looker", r"dijital(leşme| dönüşüm)|digital transformation",
        r"yapay zek|\bllm\b|machine learning|\bai\b agent|generative ai",
        r"performans (gösterge|analiz|raporla)|performance (metric|analys|report)", r"dönüşüm oranı|conversion rate|\bcpc\b|\broas\b|funnel|huni"],
    2: [r"raporla|reporting", r"\bpython\b", r"otomasyon|automation", r"dashboard", r"analitik|analytical", r"proje yönetim|project management",
        r"\bjira\b|agile|scrum", r"entegrasyon|integration|\bapi\b", r"iyileştirme önerileri|optimiz", r"\bexcel\b", r"veri odaklı|data[- ]driven"],
}


def content_fit(text: str) -> int:
    t = (text or "").lower()
    return sum(w for w, pats in _FIT_POS.items() for pat in pats if re.search(pat, t))


def broad_tr(p: li.Posting) -> bool:
    """Hedef unvan kalıbına uymayan ama TR'de okunmaya değer geniş giriş seviyesi unvan."""
    return (p.market == "TR" and not ROLE_TITLE.search(p.title) and bool(TR_BROAD_TITLE.search(p.title))
            and not ats_scan.SENIOR.search(p.title) and not off_target(p.title))


def title_reject(p: li.Posting, newest: int, applied: list[str]) -> str | None:
    """İlan metni gerektirmeyen eleme nedeni (tekrar | unvan) ya da None. Detay okunmadan önce uygulanır."""
    if str(p.id).isdigit() and newest and int(p.id) < newest - STALE_ID_GAP:
        # 2026-12-03 (kullanıcı geri bildirimi): <şirket> "Jr. Product Specialist" (<id>) "1 day ago" yeniden
        # yayınlanmıştı ama eski ID yüzünden okunmadan düştü. TR'de eski ID'li ilan artık okunur, notla işaretlenir.
        if p.market != "TR":
            return "tekrar"  # aylardır açık / repost: boş ilan riski
        note = f"eski ilan yeniden yayınlanmış (ilk yayın ~{(newest - int(p.id)) // 400_000} gün önce)"
        if note not in p.notes:
            p.notes.append(note)
    if (not ROLE_TITLE.search(p.title) and not broad_tr(p)) or ats_scan.SENIOR.search(p.title) or off_target(p.title):
        return "unvan"
    if _already_applied(p, applied):
        return "tekrar"
    return None


def load_pending(seen: dict) -> list[li.Posting]:
    if not PENDING.exists():
        return []
    out = []
    for d in json.loads(PENDING.read_text(encoding="utf-8")):
        d.pop("url", None)
        p = li.Posting(**d)
        p.notes = [n for n in p.notes if n != "detay alınamadı"]
        if p.id not in seen:
            out.append(p)
    return out


def save_pending(unread: list[li.Posting]) -> None:
    today = date.today()
    keep = [p for p in unread if not p.listed or (today - date.fromisoformat(p.listed)).days <= 21]
    PENDING.write_text(json.dumps([asdict(p) for p in keep], ensure_ascii=False, indent=0), encoding="utf-8")


def enrich_prefiltered(fresh_li: list[li.Posting], reasons: dict, budget_s: float, log=print) -> tuple[list, list, list]:
    """Unvan/tekrar elemesini detay okumadan ÖNCE yapar, kalanları TR önce okur.
    Döner: (okunan, unvanda elenen, okunamayan). Elenenler görülmüş sayılır; okunamayanlar PENDING'e yazılır."""
    newest, applied = _newest_linkedin_id(), _applied_keys()
    to_read, dropped = [], []
    for p in fresh_li:
        if why := title_reject(p, newest, applied):
            reasons[why] += 1
            p.drop_reason = why
            dropped.append(p)
        else:
            to_read.append(p)
    to_read.sort(key=lambda p: p.market != "TR")  # TR ilanları önce
    log(f"  unvan/tekrar ile detaysız elenen: {len(dropped)} · detayı okunacak: {len(to_read)}")
    li.enrich(to_read, budget_s=budget_s)
    unread = [p for p in to_read if "detay alınamadı" in p.notes]
    save_pending(unread)
    if unread:
        log(f"  detayı okunamayan {len(unread)} ilan sonraki çalıştırmaya bırakıldı ({PENDING.name})")
    return [p for p in to_read if "detay alınamadı" not in p.notes], dropped, unread


def filter_postings(fresh: list[li.Posting], max_years: int, reasons: dict, dupes: set) -> list[li.Posting]:
    kept = []
    newest = _newest_linkedin_id()
    applied = _applied_keys()
    for p in fresh:
        if why := title_reject(p, newest, applied):
            reasons[why] += 1
            continue
        if li.CLOSED_NOTE in p.notes:  # 2026-11-30: kapanmış ilan paketlenmesin
            reasons["kapandı"] = reasons.get("kapandı", 0) + 1
            continue
        if broad_tr(p):  # geniş unvan: kararı ilan metni verir
            fit = content_fit(p.description)
            if fit < CONTENT_FIT_MIN:
                reasons["unvan"] += 1
                continue
            note = f"geniş unvan, ilan metni profile uyuyor (içerik puanı {fit})"
            if note not in p.notes:
                p.notes.append(note)
        if tracker.strong_mode() and (CONTRACT_TITLE.search(p.title) or CONTRACT_DESC.search(p.description or "")):
            reasons["unvan"] += 1
            continue
        if not experience_ok(p, max_years):
            reasons["deneyim"] += 1
            continue
        if p.market == "Global" and (why := global_block(p)):
            reasons[why] = reasons.get(why, 0) + 1
            continue
        if _dupe_key(p) in dupes:
            reasons["tekrar"] += 1
            continue
        dupes.add(_dupe_key(p))
        kept.append(p)
    return kept


def _candidate(p: li.Posting) -> dict:
    slug = _slug(p)
    (ROOT / "jobs").mkdir(exist_ok=True)
    (ROOT / "jobs" / f"{slug}.txt").write_text(
        f"{p.url}\n{p.company} — {p.title} ({p.location})\n\n{p.description}", encoding="utf-8")
    return asdict(p) | {"url": p.url, "slug": slug, "relevance": relevance(p), "description": p.description[:10000],
                        "outreach": outreach_links(p), "esnetme_2yil": p.required_years is not None and p.required_years > 1, "istenen_yil": p.required_years,
                        "kidem_etiketi": p.seniority if p.required_years is None and p.seniority in SENIOR_LABELS else None,
                        "source": next((n[8:] for n in p.notes if n.startswith("kaynak: ")), "LinkedIn")}


def scan_window(today: str) -> int:
    """LinkedIn arama penceresi (gün): son taramadan bu yana geçen süre + 1 gün pay; en az 2, en fazla 14.
    Hafta sonu ve kaçırılan günler kendiliğinden kapanır; sabit 30 gün + alaka sıralaması ilanların çoğunu kaçırıyordu."""
    # 2026-11-30: hafta sonu hafif taraması (yalnızca TR, WEEKEND_LIGHT işaretli) tam tarama sayılmaz; yoksa pazartesi
    # penceresi 2 güne düşer ve cumartesi yayınlanan yurt dışı ilanlar hiç aranmazdı.
    prev = sorted(d.parent.name for d in (ROOT / "outputs" / "daily").glob("*/candidates.json")
                  if d.parent.name < today and not (d.parent / "WEEKEND_LIGHT").exists())
    if not prev:
        return 14
    gap = (date.fromisoformat(today) - date.fromisoformat(prev[-1])).days
    return max(2, min(14, gap + 1))


def run(max_years: int = 1, top: int = 15, log=print) -> Path:
    seen = _load_seen()
    today = date.today().isoformat()

    days = scan_window(today)
    log(f"LinkedIn Türkiye taranıyor (son {days} gün, en yeni önce)...")
    # 2026-11-11: 2700 s'de 33 aramanın 25'i bitebildi (429 beklemeleri); kalan 8 arama hiç yapılmadı.
    # 2026-11-27: Türkiye remote araması (yinelenen sonuç) kaldırıldı; istek sayısı yarıya indi, bütçe aynı kaldı.
    tr = [p for p in li.search(days=days, pages=10, market="TR", budget_s=3900, log=log) if not p.repost_suspect]
    log("LinkedIn yurt dışı (vize sponsorlu) taranıyor...")
    glob = [p for p in li.search(li.GLOBAL_KEYWORDS, li.GLOBAL_LOCATIONS, days=days, pages=3, market="Global", budget_s=900, log=log)
            if not p.repost_suspect]
    log("LinkedIn Avrupa geneli (sponsorluk ifadesi aranmadan) taranıyor...")
    ids = {p.id for p in glob}
    glob += [p for p in li.search(li.EUROPE_KEYWORDS, li.EUROPE_LOCATIONS, days=days, pages=5, market="Global", budget_s=900, log=log)
             if not p.repost_suspect and p.id not in ids]
    log("LinkedIn yurt dışı remote (EMEA/Avrupa/dünya geneli) taranıyor...")
    remote = [p for p in li.search(li.REMOTE_KEYWORDS, li.REMOTE_LOCATIONS, days=days, pages=3, market="Global", budget_s=600, log=log)
              if not p.repost_suspect]
    for p in remote:
        p.remote = True
    glob += remote
    log("Şirket ATS panoları (Greenhouse/Lever/Ashby/Workable/SmartRecruiters/Recruitee) taranıyor...")
    ats, errors = ats_scan.scan()
    log("Diğer kaynaklar (Techcareer/kariyer.net, Youthall, RemoteOK, WeWorkRemotely, Relocate.me, Arbeitnow) taranıyor...")
    other, source_status = sources.scan()

    pending = load_pending(seen)
    ids = {p.id for p in pending}
    fresh_li = pending + [p for p in tr + glob if _key(p) not in seen and p.id not in ids]
    log(f"Yeni LinkedIn ilanı: {len(fresh_li)} (önceki günden bekleyen {len(pending)}) → detaylar okunuyor...")
    reasons = {"unvan": 0, "deneyim": 0, "vize": 0, "dil": 0, "lokasyon": 0, "tekrar": 0}
    # Detayı okunamayan ilanlar (süre sınırı/429) bugün değerlendirilmez, görülmüş sayılmaz ve PENDING'de bekler.
    fresh_li, li_dropped, li_unread = enrich_prefiltered(fresh_li, reasons, budget_s=3600, log=log)
    fresh = fresh_li + [p for p in ats + other if _key(p) not in seen]

    kept = filter_postings(fresh, max_years, reasons, set())
    kept.sort(key=relevance, reverse=True)
    # Filtreyi geçen TÜM ilanlar aday listesine girer (2026-11-10). Önceden yalnızca ilk `top` kaydediliyor,
    # kalanlar "ertesi gün yarışsın" diye bekletiliyordu; kısa tarama penceresinde bir daha gelmedikleri için kayboluyorlardı.
    picked = kept

    out_dir = ROOT / "outputs" / "daily" / today
    out_dir.mkdir(parents=True, exist_ok=True)
    cands = [_candidate(p) for p in picked]
    # Aynı gün daha önce `ingest` ile eklenmiş web ilanları korunur.
    prev = out_dir / "candidates.json"
    if prev.exists():
        urls = {c["url"] for c in cands}
        old = json.loads(prev.read_text(encoding="utf-8"))
        cands += [c for c in old.get("candidates", []) if c["url"] not in urls]
        prev_programs = old.get("programs", [])
    else:
        prev_programs = []

    log("Yeni mezun programları ve hiring challenge'lar taranıyor...")
    try:
        programs, prog_errors = programs_scan.scan()
    except Exception as e:
        programs, prog_errors = [], [str(e)]
    programs += [x for x in prev_programs if x["url"] not in {y["url"] for y in programs}]
    by_source = {}
    for p in fresh:
        src = next((n[8:] for n in p.notes if n.startswith("kaynak: ")), "LinkedIn" if p in fresh_li else "ATS panoları")
        by_source[src] = by_source.get(src, 0) + 1
    by_source["LinkedIn"] = by_source.get("LinkedIn", 0) + len(li_dropped)
    (out_dir / "candidates.json").write_text(json.dumps({
        "date": today, "scanned": {"linkedin_tr": len(tr), "linkedin_global": len(glob), "ats": len(ats), "diger": len(other)},
        "linkedin": {"pencere_gun": days, **li.STATS, "detay_okunamayan": len(li_unread), "bekleyen_devreden": len(pending)},
        "source_status": source_status, "new_by_source": by_source,
        "new": len(fresh) + len(li_dropped), "eliminated": reasons,
        # Denetim için: detay okunmadan unvanla elenen LinkedIn ilanları (2026-11-20 kullanıcı isteği: "belki bana uygundu?")
        "unvan_elenen": [[p.company, p.title, p.url] for p in li_dropped if getattr(p, "drop_reason", "unvan") == "unvan"],
        "tekrar_elenen": [[p.company, p.title, p.url] for p in li_dropped if getattr(p, "drop_reason", "") == "tekrar"], "ats_errors": errors, "candidates": cands,
        "programs": programs, "program_errors": prog_errors,
        "followups_due": tracker.due_followups(), "interview_prep_needed": tracker.needs_prep(),
        "funnel": tracker.funnel(),
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    for p in fresh + li_dropped:
        seen[_key(p)] = today
    SEEN.write_text(json.dumps(seen, ensure_ascii=False, indent=0), encoding="utf-8")
    log(f"{len(cands)} aday → {out_dir / 'candidates.json'}  (elenen: {reasons})")
    if os.getenv("GMAIL_APP_PASSWORD"):
        log("Gmail iş alarmı mailleri (kariyer.net, WTTJ) okunuyor...")
        try:
            from src import email_alerts
            email_alerts.run(log=log)
        except Exception as e:
            log(f"  e-posta alarmları okunamadı: {e}")
    return out_dir


def ingest(items: list[dict], max_years: int = 1, log=print) -> int:
    """Claude'un tarayıcı/`site:` aramasıyla bulduğu ilanları aynı filtrelerden geçirip bugünün listesine ekler.

    items: [{"company","title","url","location","listed","description","source","market": "TR"|"Global"}]
    """
    from src.evaluator import _required_years
    seen = _load_seen()
    today = date.today().isoformat()
    path = ROOT / "outputs" / "daily" / today / "candidates.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {
        "date": today, "scanned": {}, "new": 0, "eliminated": {}, "candidates": [], "programs": []}
    fresh, already_seen = [], 0
    for it in items:
        if not it.get("url"):
            continue
        if it["url"] in seen:
            already_seen += 1
            log(f"  daha önce görüldü ({seen[it['url']]}): {it.get('company', '')} — {it.get('title', '')}")
            continue
        desc = it.get("description") or ""
        # LinkedIn ilanları günlük taramayla aynı anahtarla (sayısal ID) tutulur; aksi halde tekrar görünür.
        li_id = it.get("linkedin_id") or (m.group(1) if (m := re.search(r"linkedin\.com/jobs/view/(\d+)", it["url"])) else None)
        if li_id and li_id in seen:
            already_seen += 1
            continue
        p = li.Posting(id=li_id or it["url"], title=it.get("title", ""), company=it.get("company", ""),
                       location=it.get("location", ""), listed=it.get("listed", ""), remote="remote" in it.get("location", "").lower(),
                       market=it.get("market") or "TR", seniority=it.get("seniority", ""), description=desc,
                       required_years=_required_years(desc))
        p.notes.append(f"kaynak: {it.get('source', 'web arama')}")
        if p.market == "Global":
            li.classify_global(p, desc)
        fresh.append(p)
    reasons = {"unvan": 0, "deneyim": 0, "vize": 0, "dil": 0, "lokasyon": 0, "tekrar": 0, "gorulmus": already_seen}
    existing = {_dupe_key(li.Posting(c["url"], c["title"], c["company"], "", "", False)) for c in data["candidates"]}
    kept = filter_postings(fresh, max_years, reasons, existing)
    data["candidates"] += [_candidate(p) for p in kept]
    for k, v in reasons.items():
        data["eliminated"][k] = data["eliminated"].get(k, 0) + v
    data.setdefault("scanned", {})["web"] = data.get("scanned", {}).get("web", 0) + len(items)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    for p in fresh:
        seen[_key(p)] = today
    SEEN.write_text(json.dumps(seen, ensure_ascii=False, indent=0), encoding="utf-8")
    log(f"{len(items)} web ilanı → {len(kept)} eklendi (elenen: {reasons})")
    return len(kept)
