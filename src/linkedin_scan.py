"""LinkedIn ilan modeli (Posting), vize/remote sınıflandırması ve repost tespiti.

PUBLIC SÜRÜM: Kişisel kullanımda bu modül ilanları LinkedIn'den otomatik çekiyordu. Otomatik
erişim LinkedIn Kullanım Koşulları'na aykırı olduğu için ağ erişimi bu sürümden çıkarıldı:
search() boş liste döner, enrich() hiçbir şey yapmaz. Sınıflandırma ve filtre mantığı aynen
duruyor; ilanlar e-posta alarmları, ATS API'leri veya `main.py ingest` ile gelir.

Tazelik: LinkedIn "listed" tarihi repost'ta sıfırlanır. İlan ID'leri artan sırayla
verildiği için, ≥21 gün önce listelenmiş ilanların medyan ID'sinden küçük ID'li
ilanlar "repost şüpheli" işaretlenir.
"""
import html
import re
import statistics
import time
import unicodedata
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import date

from src.evaluator import _required_years

SEARCH_URL = None  # public sürümde ağ erişimi yok (bkz. modül açıklaması)
DETAIL_URL = None
UA = {"User-Agent": "Mozilla/5.0"}

DEFAULT_KEYWORDS = [
    # 2026-11-20: süre sınırı (429 beklemeleri) listenin sonunu kesiyor; 0-2 yıllık TR ilanlarının en verimli
    # aramaları bu yüzden başa alındı (önceden sonda oldukları için 11-20'de iki kez atlandılar).
    "uzman yardımcısı", "management trainee", "yönetici adayı", "yapay zeka",
    "product analyst", "product specialist", "junior product manager", "associate product manager",
    "product owner", "business analyst", "iş analisti", "system analyst", "sistem analisti",
    "data analyst", "veri analisti", "AI engineer", "machine learning engineer", "automation",
    "otomasyon", "yeni mezun", "new grad", "solutions engineer", "product operations", "forward deployed", "deployment strategist",
    "junior data scientist", "veri bilimci", "business intelligence", "iş zekası", "BI analyst",
    "junior data engineer", "analytics engineer", "reporting analyst", "raporlama uzmanı",
    # 2026-11-10: Türkiye'de 0-2 yıllık ilanların çoğu "Associate" seviyesinde (f_E=3); bu başlıklar listenin başında.
]
# (konum, ek parametre): f_WT=2 → remote
# Türkiye geneli (aday her şehirde çalışabilir) + yoğun pazarlar ayrıca + remote.
# "Türkiye" İstanbul ve Bursa'yı zaten kapsar; ayrı aramalar istek sayısını ikiye katlayıp 429'a yol açıyordu.
# 2026-11-27: ("Türkiye", "&f_WT=2") kaldırıldı. Misafir uçta remote filtresi Türkiye için yok sayılıyor:
# 5 anahtar kelimede (product analyst, veri analisti, yapay zeka, business analyst, …) iki arama aynı ilanları
# döndürdü (fark 0-1 ilan, aramalar arası yeni yayınlanan). İkinci arama yalnızca istek ve 429'u ikiye katlıyordu;
# 27.11'de 34 TR aramasının 16'sı bu yüzden süre sınırına takıldı.
DEFAULT_LOCATIONS = [("Türkiye", "")]

# Yurt dışı: anahtar kelimeye "visa sponsorship" eklenir; LinkedIn ilan metninde arar.
GLOBAL_KEYWORDS = [f'{k} "visa sponsorship"' for k in (
    "product analyst", "associate product manager", "product operations", "business analyst",
    "data analyst", "data scientist", "BI analyst", "analytics engineer", "AI engineer",
    "solutions engineer", "automation", "graduate",
)]
# 2026-11-11: ülke listesi (DE/NL/IE/UK/ES/PT) İsveç, Çekya vb. ilanları hiç görmüyordu; tek "Europe" araması hepsini kapsar.
GLOBAL_LOCATIONS = [("Europe", ""), ("European Union", "&f_WT=2")]

# Avrupa geneli, sponsorluk ifadesi ARANMADAN: AB ülkelerinin çoğunda çalışma izni iş teklifiyle işveren üzerinden
# alınır ve ilanlar bunu yazmaz. Bu ilanlar classify_global'da "eu-unknown" olur (dil/çalışma hakkı şartı yoksa).
EUROPE_KEYWORDS = [
    "associate product manager", "junior product manager", "product analyst", "product owner", "business analyst",
    "data analyst", "junior data scientist", "BI analyst", "AI engineer", "early career", "graduate program",
]
EUROPE_LOCATIONS = [("Europe", "")]
# Sponsor lisansı/kota rejimi: sponsorluk yazmıyorsa fiilen izin alınamaz → açık sponsorluk şart.
SPONSOR_REQUIRED_LOC = re.compile(r"united kingdom|england|scotland|wales|london|netherlands|amsterdam|rotterdam|utrecht"
                                  r"|eindhoven|the hague|switzerland|zurich|zürich|geneva|basel|lausanne", re.I)
LOCAL_LANG = re.compile(
    # [^.;] ve "english" engeli: "Fluent English is required; German ... a plus" Almanca şartı değil (2026-11-19).
    r"(fluent|native|proficien|excellent|very good|strong|business[- ]level|c1|c2|working knowledge)(?:(?!english|plus|advantage|nice)[^.;]){0,40}"
    r"\b(german|dutch|french|swedish|danish|norwegian|finnish|czech|polish|italian|spanish|portuguese|hungarian"
    r"|romanian|greek|slovak|slovenian|croatian|bulgarian|lithuanian|latvian|estonian|flemish)\b"
    r"|\b(german|dutch|french|swedish|danish|norwegian|finnish|czech|polish|italian|spanish|portuguese|hungarian"
    r"|romanian|greek|slovak)\b[^.]{0,30}(required|is a must|mandatory|essential|native|fluent)"
    r"|deutschkenntnisse|sehr gute deutsch|flie(ß|ss)end(e|es)? deutsch|svenska|nederlands|français courant",
    re.I,
)
EN_WORDS = re.compile(r"\b(the|and|you|with|for|our|will|are|team|experience)\b", re.I)


def needs_local_language(text: str) -> bool:
    """Yerel dil şartı ya da ilan metni İngilizce değil (Almanca/İsveççe vb. ilan → dil şartı var sayılır)."""
    words = len(text.split())
    return bool(LOCAL_LANG.search(text)) or (words > 80 and len(EN_WORDS.findall(text)) / words < 0.04)

VISA_NEG = re.compile(
    r"right to work|work permit (is )?required|must (already )?(be|have)[^.]{0,40}(eligib|authori[sz]|right|permit|citizen)"
    r"|(not|unable to|cannot|can't|do not|don't|won't)[^.]{0,30}sponsor|sponsorship (is )?not|no (visa )?sponsorship"
    r"|(not|unable to|cannot|can't|do not|don't|won't)[^.]{0,30}(help|assist|support)[^.]{0,25}(visa|work permit|immigration)"
    r"|without (the need for )?(visa )?sponsorship|eu citizen|eu passport"
    r"|visa sponsorship:?\s*no\b|relocation:?\s*no relocation"  # <şirket> alt bilgi alanı: "VISA Sponsorship No" (2026-11-24)
    r"|(australian|us|u\.s\.|uk|british|canadian) citizen|citizenship (is )?required|security clearance|permanent resident",
    re.I,
)
# 2026-11-24: Bosch Romania "Relocation package - If you're being recruited from more than 50 km away ... 2500 RON"
# yurt içi taşınma yardımı vize sponsorluğu sayılıyordu. Mesafe/şehir içi ifadeli taşınma desteği pozitif sayılmaz.
DOMESTIC_RELOC = re.compile(r"relocation (support|package|assistance)[^.]{0,80}\d+\s*km[^.]*\.?"
                            r"|relocation (support|package|assistance)[^.]{0,60}(within|inside) (the )?(country|city)[^.]*\.?", re.I)
VISA_POS = re.compile(
    r"visa sponsorship|sponsor (your |a |the )?(work )?visa|relocation (support|package|assistance)"
    r"|we (can|will|do) sponsor|blue card|skilled worker visa|highly skilled migrant|kennismigrant|visa support"
    # 2026-12-04: <şirket> "Visa & Language Support: We'll support you during your visa process" + "Relocation
    # Support ... further away than 300km" kaçtı: 300km ifadesi DOMESTIC_RELOC'a takıldı, vize cümlesi eşleşmedi.
    r"|visa (&|and) [a-z]+ support|visa (process|application) support|visa assistance"
    r"|(support|help|assist)(s|ing)? (you )?(during|with|through) (your |the )?(work )?visa"
    r"|(support|help|assist)(s|ing)? (you )?(during|with|through) (your |the )?(visa|immigration|work permit) (process|application)",
    re.I,
)


# Yurt dışı remote: vize gerekmez; Türkiye'den çalışılabilirlik metinden okunur.
REMOTE_KEYWORDS = ["product analyst", "associate product manager", "product operations", "data analyst",
                   "business analyst", "AI engineer", "automation specialist", "solutions engineer", "junior"]
REMOTE_LOCATIONS = [("EMEA", "&f_WT=2"), ("Europe", "&f_WT=2"), ("Worldwide", "&f_WT=2")]
REMOTE_OK = re.compile(r"anywhere|worldwide|global|emea|europe|türkiye|turkey|turkiye|\bcet\b|gmt\s*\+?\s*[0-4]\b|utc\s*\+?\s*[0-4]\b"
                       r"|contractor|b2b", re.I)
REMOTE_BLOCK = re.compile(r"\b(us|usa|u\.s\.|united states|north america|canada|latam|americas)\b[^.]{0,25}\b(only|based|residents?)\b"
                          r"|must (be located|reside|live) in (the )?(us|united states|uk|eu|germany|netherlands|spain|france|poland)"
                          r"|\bus[- ]only\b|right to work in", re.I)


def remote_scope(location: str, desc: str) -> str:
    """worldwide | blocked | unknown — remote ilanın Türkiye'den yapılabilirliği."""
    if REMOTE_BLOCK.search(f"{location} {desc[:4000]}"):
        return "blocked"
    return "worldwide" if REMOTE_OK.search(location) or re.search(r"work from anywhere|fully remote, worldwide", desc, re.I) else "unknown"


# Remote araması (f_WT=2) her sonucu remote sayıyordu; şehir lokasyonlu, hibrit/ofis şartlı ilanlar "remote-unknown"
# olarak geçiyordu (2026-11-19: 73 adayın 59'u bu sınıftı, hiçbiri uygun değildi). Metinde ofis şartı → remote değil.
ONSITE = re.compile(r"\bhybrid\b|hibrit|\bon-?site\b(?! onboarding)|in[- ]office|office[- ]based|\d\s*(days?|x) (a|per) week (in|at|from) (the|our)? ?office"
                    r"|(based|located) in (our|the) \w+ office|relocat(e|ion) to", re.I)
# Son 10 günün 155 remote-unknown ilanının 131'inde metinde remote ifadesi yoktu; LinkedIn f_WT=2 etiketi güvenilmez.
REMOTE_MENTION = re.compile(r"\bremote(ly)?\b|work from (home|anywhere)|distributed (team|company)|uzaktan", re.I)


def classify_global(p: "Posting", text: str) -> None:
    """Yurt dışı ilanın vize/remote sınıfı: sponsor | conditional | remote-worldwide | remote-unknown | blocked | unknown."""
    p.visa = visa_status(text)
    if p.remote and p.visa in ("unknown", "n/a"):
        scope = remote_scope(p.location, text)
        p.visa = {"worldwide": "remote-worldwide", "blocked": "blocked"}.get(scope, "remote-unknown")
        if p.visa == "remote-unknown" and ONSITE.search(text):
            p.visa = "blocked"
            p.notes.append("remote değil: hibrit/ofis şartı")
        elif p.visa == "remote-unknown" and not REMOTE_MENTION.search(text):
            p.visa = "blocked"
            p.notes.append("remote değil: metinde remote ifadesi yok (LinkedIn remote etiketi)")
    elif p.visa == "unknown":
        if needs_local_language(text):
            p.visa = "blocked"
            p.notes.append("yerel dil şartı / İngilizce olmayan ilan")
        elif not SPONSOR_REQUIRED_LOC.search(p.location):
            p.visa = "eu-unknown"
            p.notes.append("vize belirtilmemiş: AB'de iş teklifiyle izin; ön yazıda belirt")


def visa_status(desc: str) -> str:
    """sponsor | conditional | blocked | unknown.

    Negatif ifadeler metinden çıkarıldıktan sonra pozitif aranır: "Visa sponsorship is not
    available" → blocked; "We can sponsor visas to Germany; otherwise right to work" → conditional.
    """
    desc = DOMESTIC_RELOC.sub(" ", desc)
    pos = VISA_POS.search(VISA_NEG.sub(" ", desc))
    if VISA_NEG.search(desc):
        return "conditional" if pos else "blocked"
    return "sponsor" if pos else "unknown"
NEGATIVE_TITLE = re.compile(
    r"senior|sr\.|kıdemli|lead|head|müdür|direktör|director|stajyer|intern|staj|java|\.net|frontend|front-end|"
    r"react native|ios|android|sales|satış|muhasebe|accounting|insan kaynak|call|çağrı|teknisyen|technician|"
    r"elektrik|mechanical|plc|scada|tekstil|üretim|production|kalite|quality|depo",
    re.I,
)


@dataclass
class Posting:
    id: str
    title: str
    company: str
    location: str
    listed: str
    remote: bool
    market: str = "TR"
    visa: str = "n/a"
    seniority: str = ""
    description: str = ""
    repost_suspect: bool = False
    required_years: int | None = None
    applicants: str = ""
    notes: list[str] = field(default_factory=list)

    @property
    def url(self) -> str:
        return self.id if self.id.startswith("http") else f"https://www.linkedin.com/jobs/view/{self.id}"


# LinkedIn misafir uçları ~30 hızlı istekten sonra 429 döner. Önceden bu hata sessizce yutuluyor ve
# o anahtar kelime/konum hiç taranmıyordu (2026-11-10 tespiti). Artık bekleyip yeniden denenir ve sayılır.
STATS = {"istek": 0, "429": 0, "atlanan": 0}
# Misafir arama ucu sayfa başına 10 ilan döner (2026-11-10 ölçümü). Kod 25 varsayıyordu: ilk sayfadan sonra
# duruyor ve her aramada yalnızca 10 ilan görüyordu.
PAGE_SIZE = 10


def _get(url: str, retries: int = 2) -> str:
    import urllib.error
    for attempt in range(retries + 1):
        STATS["istek"] += 1
        try:
            req = urllib.request.Request(url, headers=UA)
            return urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "ignore")
        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == retries:
                raise
            STATS["429"] += 1
            time.sleep(30 * (attempt + 1))
    raise RuntimeError("unreachable")


def _field(pattern: str, text: str) -> str:
    m = re.search(pattern, text, re.S)
    # NFKC: "𝐁𝐮𝐬𝐢𝐧𝐞𝐬𝐬 𝐀𝐧𝐚𝐥𝐲𝐬𝐭" gibi süslü Unicode unvanları düz metne çevirir (2026-12-03: unvan filtresinden kaçıyordu)
    return unicodedata.normalize("NFKC", html.unescape(re.sub(r"\s+", " ", m.group(1)).strip())) if m else ""


def search(keywords=DEFAULT_KEYWORDS, locations=DEFAULT_LOCATIONS, days: int = 30, pages: int = 2,
           delay: float = 1.5, market: str = "TR", budget_s: float = 1200, log=None) -> list[Posting]:
    """sortBy=DD: en yeni ilanlar önce gelir; günlük taramada kısa `days` penceresiyle birlikte, sayfa
    sınırına takılmadan o günlerin TÜM ilanlarını görmeyi sağlar (alaka sıralaması 50 ilanla kesiliyordu)."""
    if not SEARCH_URL:
        if log:
            log("LinkedIn taraması public sürümde kapalı; atlanıyor.")
        return []
    seen: dict[str, Posting] = {}
    deadline = time.monotonic() + budget_s  # süre sınırı: aşılırsa kalan aramalar atlanır ve sayılır
    for i, kw in enumerate(keywords, 1):
        if time.monotonic() > deadline:
            STATS["sure_doldu"] = STATS.get("sure_doldu", 0) + len(keywords) - i + 1
            # Kurtarma taraması (recover_linkedin.py --missing) hangi aramaları tekrarlayacağını buradan okur.
            STATS.setdefault("eksik_aramalar", []).extend(f"{market}:{k}" for k in keywords[i - 1:])
            break
        if log:
            log(f"  [{i}/{len(keywords)}] {kw} · şimdiye kadar {len(seen)} ilan · 429: {STATS['429']}")
        for loc, extra in locations:
            for page in range(pages):
                q = urllib.parse.urlencode({"keywords": kw, "location": loc, "f_TPR": f"r{days * 86400}",
                                            "f_E": "1,2,3", "sortBy": "DD", "start": page * PAGE_SIZE})
                try:
                    body = _get(f"{SEARCH_URL}?{q}{extra}")
                except Exception:
                    STATS["atlanan"] += 1
                    # arama (ya da sonraki sayfaları) alınamadı: kurtarma listesine yaz
                    miss = STATS.setdefault("eksik_aramalar", [])
                    if f"{market}:{kw}" not in miss:
                        miss.append(f"{market}:{kw}")
                    break
                cards = body.split('data-entity-urn="urn:li:jobPosting:')[1:]
                for c in cards:
                    jid = c.split('"')[0]
                    title = _field(r'base-search-card__title">(.*?)</h3>', c)
                    if jid in seen or NEGATIVE_TITLE.search(title):
                        continue
                    seen[jid] = Posting(
                        id=jid, title=title,
                        company=re.sub(r"<[^>]+>", "", _field(r'base-search-card__subtitle">(.*?)</h4>', c)).strip(),
                        location=_field(r'job-search-card__location">(.*?)</span>', c),
                        listed=_field(r'datetime="(.*?)"', c), remote=bool(extra), market=market,
                    )
                if len(cards) < PAGE_SIZE:
                    break
                time.sleep(delay)
            time.sleep(delay)
    postings = list(seen.values())
    _flag_reposts(postings)
    return sorted(postings, key=lambda p: p.listed, reverse=True)


# Kasım 2026 gözlemi: ID'ler günde ~0.4M artıyor; 5M ≈ 12 gün. Eski kovadaki gerçek
# ilanların medyanın biraz altında kalması normal, bu pay onları korur.
OLD_BUCKET_MARGIN = 5_000_000


def _flag_reposts(postings: list[Posting], today: date | None = None) -> None:
    today = today or date.today()
    age = {p.id: (today - date.fromisoformat(p.listed)).days for p in postings if p.listed}
    old_ids = [int(p.id) for p in postings if age.get(p.id, 0) >= 21]
    if len(old_ids) < 5:
        return
    anchor = statistics.median(old_ids)
    for p in postings:
        recent = age.get(p.id, 0) < 21
        if int(p.id) < anchor - (0 if recent else OLD_BUCKET_MARGIN):
            p.repost_suspect = True
            p.notes.append("ID, listelenme tarihinden eski: muhtemelen repost")


# 2026-11-30 (kullanıcı isteği: "bulduğun ilanlar kapanmış oluyor, bundan bıktım"): giriş gerektirmeyen detay
# sayfasında kapanmış ilanın iki izi var: açık "No longer accepting applications" yazısı (<şirket>
# <id>) ya da üst karttaki CTA kutusunun boş gelmesi, yani hiç Apply butonu olmaması (<şirket> <id>,
# <şirket> <id>). Açık ilanlarda (<şirket> <id>, <şirket> <id>) kutuda Apply butonu var.
# Apply butonunun olması ilanın açık olduğunu GARANTİ ETMEZ (dış ATS'de kapanmış olabilir); yalnızca kapalılık kesin sinyaldir.
CLOSED_NOTE = "başvuruya kapalı"
_CLOSED_TEXT = re.compile(r"no longer accepting applications|closed-job|başvuru kabul edilmiyor", re.I)


def is_closed(body: str) -> bool:
    if _CLOSED_TEXT.search(body):
        return True
    m = re.search(r'top-card-layout__cta-container[^>]*>(.*?)</div>', body, re.S)
    return bool(m) and "top-card-layout__cta" not in m.group(1)


def enrich(postings: list[Posting], delay: float = 0.8, budget_s: float = 1500) -> None:
    """İlan detayından başvuru sayısı ve minimum deneyim yılını okur. Süre sınırı aşılırsa kalanlara
    "detay alınamadı" notu düşer; günlük tarama bunları görülmüş saymaz, ertesi gün yeniden dener."""
    if not DETAIL_URL:
        return
    deadline = time.monotonic() + budget_s
    for p in postings:
        if time.monotonic() > deadline:
            p.notes.append("detay alınamadı")
            continue
        try:
            body = _get(DETAIL_URL.format(p.id))
        except Exception:
            p.notes.append("detay alınamadı")
            continue
        if is_closed(body):
            p.notes.append(CLOSED_NOTE)
        p.applicants = _field(r"num-applicants__caption[^>]*>(.*?)<", body)
        crit = re.search(r'job-criteria-subheader">\s*Seniority level\s*</h3>\s*<span[^>]*>\s*(.*?)\s*</span>', body, re.S)
        p.seniority = html.unescape(crit.group(1)).strip() if crit else ""
        desc = _field(r"show-more-less-html__markup[^>]*>(.*?)</div>", body)
        text = html.unescape(re.sub(r"<[^>]+>", " ", desc))
        p.description = re.sub(r"\s+", " ", text).strip()
        p.required_years = _required_years(text)
        if p.market == "Global":
            classify_global(p, text)
        time.sleep(delay)


def to_dicts(postings: list[Posting]) -> list[dict]:
    return [asdict(p) | {"url": p.url} for p in postings]
