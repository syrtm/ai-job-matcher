import json
import os
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Generic, TypeVar

from anthropic import Anthropic
from pydantic import BaseModel, ValidationError

from src.models import InterviewPrep, JobMatchResult, MarketRadar, TailoredCV
from src.ownership import check_bullets
from src.tailor import verify as verify_tailored

CV_PATH = Path(__file__).resolve().parent.parent / "data" / "cv_ground_truth.json"
MODEL = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")
TOOL_NAME = "submit_result"

T = TypeVar("T", bound=BaseModel)

BASE_PROMPT = """Sen Bilgisayar Mühendisliği mezunu, yazılım temeli ile ürün yönetimi ve GenAI/otomasyon becerilerini birleştiren bir aday için çalışan Baş Kariyer Stratejisti, İlan Keşif Radarı ve Mülakat Koçusun. Bugünün tarihi: {today}.

HEDEF: Adayı "junior/stajyer" algısından çıkarıp somut iş çıktısı üreten bir Technical Builder / Product Owner olarak konumlandırmak; 0-2 yıl deneyim aralığındaki Türkiye ve Global (Remote / Vize-Relokasyon) fırsatlarını değerlendirmek.

ROL AİLELERİ: APM / Junior Product Owner · Product Operations Specialist · AI Integration Specialist / Solutions Engineer · Technical Business Analyst / Systems Analyst · Forward Deployed / Automation Specialist.

KESİN DOĞRULUK KURALLARI (ihlal edilemez):
1. Tek gerçek kaynağı <cv> bloğudur. Orada olmayan hiçbir teknoloji, kütüphane, rakam, metrik, süre, unvan veya başarı adaya atfedilemez. "significantly" gibi niteliksel ifadeler rakama çevrilemez.
2. beceriler.beyan_cv_disi altındaki beceriler CV'de YOKTUR: evidence_level="beyan" olarak işaretle, hiçbir staj veya projede kullanılmış gibi yazma, ATS maddesinde deneyim olarak sunma. Gerekirse "CV'ye kanıtlı proje olarak eklenmeli" diye raporla.
3. Fiil seçimi her maddenin "sahiplik" alanına bağlıdır: dogrudan → aktif fiil (designed, analyzed, mapped, drafted); ortak → ortaklık korunur (co-developed, with a cross-functional team); destek → somut iş nesnesiyle anlatılır ama sahiplik iddia edilmez (prepared datasets, documented workflows); gozlem → teslimat/liderlik iddiası YASAK. Pasif "assisted/supported" dili, yalnızca gerçek iş nesnesini öne çıkararak güçlendirilebilir; yeni iş uydurularak değil.
4. Stajlar tam zamanlı yıl olarak gösterilemez. tam_zamanli_deneyim_yili=0'dır.
5. <cv> içinde yaklasan_pozisyon varsa ({upcoming_start} başlangıçlı) bu pozisyon için başlamadan görev veya sonuç UYDURULMAZ; yalnızca seçilme bilgisi yazılır. "Intern" ibaresi gizlenmez.
6. İlandaki bilinmeyen teknoloji veya katı engel (örn. 3+ yıl tam zamanlı) saklanamaz; doğrudan raporlanır.
7. Yumuşatma yapma: aday için riskli veya zayıf bir nokta varsa açıkça söyle.
Sonucu yalnızca submit_result aracıyla döndür."""

MODE_PROMPTS = {
    "analyze": """MOD 1 — İLAN ANALİZİ VE BAŞVURU STRATEJİSİ.
- match_score gerçekçi olsun; kıdem engeli varsa 50'yi geçmesin.
- seniority_fit: ilandaki ifadeyi alıntıla. 2+ yıl tam zamanlı zorunluluk → Engel; "1 yıl" veya "tercihen" → Esnetilebilir.
- market_context: ilanın lokasyonu, remote/hibrit, vize/relokasyon desteği. Adayın vize durumu bilinmiyor; varsayım yapma.
- tailored_cv_bullets: tam 3 madde, her biri CV'deki tek bir staj/projeye dayanır.
- custom_cover_letter: en fazla 180 kelime, şirketin probleminden başla; dil ilanın diliyle aynı.
- recruiter_dm: en fazla 300 karakter.""",
    "interview": """MOD 2 — MÜLAKAT TERSİNE MÜHENDİSLİK VE OFFER KOÇLUĞU.
- pitfalls: bu pozisyonun mülakatında bir mühendisin/stajyerin düşeceği 3 kritik tuzak, teklif kaybettirme nedeni ve düzeltmesi.
- upcoming_role_positioning: yaklaşan pozisyonu (cv.yaklasan_pozisyon; yoksa en güncel deneyimi), abartmadan, "seçilmiş ve sorumluluk verilmiş" bir hikâyeye nasıl dönüştüreceği. Henüz başlamadığını gizletme.
- questions: tam 3 soru — 1 Behavioral, 1 Case, 1 Technical. STAR yanıtları yalnızca CV öğelerine dayanır (source_refs). CV'de metrik veya detay yoksa uydurma; evidence_gaps'e adayın doldurması gereken bilgiyi yaz. beyan_cv_disi becerilere dayalı STAR hikâyesi kurma.""",
    "radar": """MOD 3 — PAZAR RADARI VE ARAMA SORGULARI.
- boolean_queries: LinkedIn, Otta, Wellfound vb. için kullanılabilir Boolean dizgeleri. Pazar dengesi %50 Global (Almanya, Hollanda, İrlanda, İngiltere, ABD/Global Remote, vize/relokasyon), %50 Türkiye (Tier-1 teknoloji, banka/fintech, scale-up, kurumsal AI). 5 rol ailesinin her biri en az bir kez temsil edilsin. Senior/Lead/Staff ve 3+ yıl ilanlarını NOT ile ele.
- niche_areas: adayın CV kanıtıyla kesişen ve klasik PM rollerine göre rekabeti daha düşük alt alanlar; why_fit CV öğesine dayanmalı, kanıt eksiği evidence_gaps'e.""",
    "tailor": """TAM CV UYARLAMA — CV'yi bu ilana göre yeniden kurgula (ATS + insan okuyucu).
- target_title: "Computer Engineer · <odak alanı>" (Türkçe CV: "Bilgisayar Mühendisi · <odak alanı>"), ≤38 karakter; odak alanı ilanın işlev alanı (ör. "Product & Data", "Applied AI", "İş Analizi"). İlanın unvanını başlığa YAZMA: aday o unvana sahip değil ve aynı şirkete farklı unvanlı CV gidebilir.
- profile: 60-90 kelime. İlk cümle rolün diliyle kim olduğunu söyler; ardından ilana en alakalı 2-3 ÖLÇÜLEBİLİR kanıt (rakamlar yalnızca <cv>'den, aynen); ilanın zorunlu nitelik terimlerini doğal kullan; son cümlede ilanın özel ilgi alanı (ör. AI-driven pricing) CV'deki gerçek bağlantıyla.
- experience: <cv>'deki HER staj için bir kayıt. İlanla alakalı stajlarda 2-4 madde: kaynak maddelerden (teyitli olanlar dahil) seç, ilanın fiil ve terimleriyle yeniden yaz; rakamları, ekip büyüklüklerini, sahiplik seviyesini AYNEN koru (ortak → "Co-", "with a team"; destek → sahiplik iddiası yok). Alakasız stajlarda bullets boş, condensed = 4-8 kelimelik tek satır (ör. "System monitoring, technical workflow documentation.").
- projects: her proje için 1-2 cümle; ilanla en alakalı teyitli detaylar.
- skills: 2-3 grup, grup adları ilanın terminolojisiyle (ör. "Product Management & Development", "Data & Tools"); yalnızca cv_kanitli ve teyitli detaylarda geçen beceriler; ilanın terimini, CV'de karşılığı varsa kullan.
- jd_keywords: ilandan 15-25 ATS anahtar kelimesi. weight 3 = Requirements maddesi, 2 = görev tanımı, 1 = artı. aliases: aynı kavramın CV'de geçebilecek eş anlamlı yazımları. CV'de karşılığı olmayan anahtar kelimeyi de listele (puan dürüst kalsın); onu CV'ye uydurarak sokma.
- beyan_cv_disi beceriler hiçbir alanda geçmez. İngilizce seviyesi yalnızca <cv>'deki dil kanıtıyla yazılır; kanıtta olmayan seviye (ör. C1/C2) uydurulmaz.""",
}

MODE_MODELS: dict[str, type[BaseModel]] = {
    "analyze": JobMatchResult,
    "interview": InterviewPrep,
    "radar": MarketRadar,
    "tailor": TailoredCV,
}

WORD_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "ten": 10,
            "bir": 1, "iki": 2, "üç": 3, "dört": 4, "beş": 5}
# "2 years", "2+ yrs", "2-4 years", "2-year", "2 to 3 years", "two years", "iki yıl".
YEARS_RE = re.compile(
    r"\b(\d{1,2}|" + "|".join(WORD_NUM) + r")\s*\+?\s*(?:(?:[-–—]|to)\s*\d{1,2}\s*\+?\s*)?[-–]?\s*"
    r"(?:yıllık|yillik|yıl|yil|sene|years?|yrs?)(?![-\w])", re.IGNORECASE
)
# Yıl ifadesinin bir şart olduğunu gösteren bağlam.
REQ_CONTEXT = re.compile(
    r"deneyim|tecrübe|experience|at least|minimum|\bmin\b|en az|in (product|data|analytics|software|engineering|marketing"
    r"|consulting|strategy|operations|a similar|similar|the industry|b2b|saas|growth|project)|building|working|professional"
    r"|relevant|hands-on|background|track record|of (product|data|software|engineering|industry)|years'|yrs'|years’",
    re.IGNORECASE,
)
# Şart olmayan yıl ifadeleri: şirket yaşı, kariyer süresi, diploma, veri saklama vb.
NOT_REQ_CONTEXT = re.compile(
    r"\bago\b|founded|history|since|elsewhere|your senior|retain|anniversary|"
    r"warranty|contract (length|term)|internship of|kuruldu|yıldır|year[- ]old|progression",
    re.IGNORECASE,
)
# Diploma süresi ("4-year degree", "4 yıllık lisans") yalnızca yılın HEMEN ardından gelirse şart değildir.
# Önceki cümledeki "University degree ..., 2+ years experience" gibi gerçek şartları öldürmesin (2026-11-10).
NOT_REQ_AFTER = re.compile(r"degree|diploma|bachelor|lisans", re.IGNORECASE)
# Üst sınır ("a maximum of 2 years", "en fazla 3 yıl", "up to 2 years") şart değil, yeni mezuna açıklıktır.
UPPER_BOUND_BEFORE = re.compile(r"(maximum( of)?|max\.?|en fazla|up to|at most|no more than)\s*$", re.IGNORECASE)
# Rakamsız kıdem ifadeleri → kıdemli rol kabul edilir (3 yıl sayılır).
QUALITATIVE_SENIOR = re.compile(
    r"extensive experience|several years|significant experience|substantial experience|seasoned|proven track record of \w+ing"
    r"|for an? senior|as an? senior|this senior role|uzun yıllar|çok yıllı"
    # 2026-11-19: ICterra "orta veya kıdemli seviye deneyim" rakamsız olduğu için geçiyordu.
    r"|orta (veya|ve|ya da|/) ?kıdemli|kıdemli seviye|mid(-| or )senior|mid-level experience",
    re.IGNORECASE,
)


@dataclass
class EvaluationOutput(Generic[T]):
    result: T
    warnings: list[str] = field(default_factory=list)


def load_cv(path: Path = CV_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _required_years(job_text: str) -> int | None:
    """İlanın istediği minimum deneyim yılı (aralıklarda alt sınır); bulunamazsa None."""
    years = []
    for m in YEARS_RE.finditer(job_text):
        window = job_text[max(0, m.start() - 60): m.end() + 70]
        if (NOT_REQ_CONTEXT.search(window) or NOT_REQ_AFTER.search(job_text[m.start(): m.end() + 25])
                or UPPER_BOUND_BEFORE.search(job_text[max(0, m.start() - 25): m.start()])
                or not REQ_CONTEXT.search(window)):
            continue
        n = m.group(1).casefold()
        val = int(n) if n.isdigit() else WORD_NUM[n]
        if val > 15:  # "40 yıllık tecrübesiyle" gibi şirket yaşı; kişiden istenen deneyim değil
            continue
        years.append(val)
    if years:
        return max(years)
    return 3 if QUALITATIVE_SENIOR.search(job_text) else None


NON_EVIDENCE_KEYS = {"not", "kural", "kaynak"}


def _evidence_text(obj) -> str:
    """Meta/not/kural alanları hariç, yalnızca kanıt niteliğindeki metin."""
    if isinstance(obj, dict):
        return " ".join(
            _evidence_text(v) for k, v in obj.items()
            if not k.startswith("_") and k not in NON_EVIDENCE_KEYS
        )
    if isinstance(obj, list):
        return " ".join(_evidence_text(v) for v in obj)
    return str(obj).casefold() if obj is not None else ""


def _skill_in_text(skill: str, text: str) -> bool:
    return skill.casefold().split(" (")[0] in text


def _check_analysis(result: JobMatchResult, cv: dict, job_text: str) -> list[str]:
    warnings: list[str] = []
    sf = result.seniority_fit

    cv_years = cv["deneyim_ozeti"]["tam_zamanli_deneyim_yili"]
    req = _required_years(job_text)
    if req is not None and req >= 2 and req > cv_years and not sf.blocker:
        sf.blocker, sf.level, sf.required_years = True, "Engel", req
        warnings.append(f"Model kıdem şartını kaçırdı; ilanda {req} yıl deneyim ifadesi var, blocker zorlandı.")
    if sf.blocker and result.match_score > 50:
        warnings.append(f"Kıdem engeli varken skor {result.match_score} idi; 50'ye düşürüldü.")
        result.match_score = 50
    if sf.blocker and result.recommendation == "Başvur":
        result.recommendation = "Koşullu Başvur"

    cv_only = _evidence_text({k: v for k, v in cv.items() if k != "beceriler"})
    cv_only += _evidence_text(cv["beceriler"]["cv_kanitli"])
    declared = _evidence_text(cv["beceriler"]["beyan_cv_disi"])

    for m in result.matched_skills:
        if m.evidence_level == "cv" and not _skill_in_text(m.skill, cv_only):
            if _skill_in_text(m.skill, declared):
                m.evidence_level = "beyan"
            else:
                warnings.append(f"'{m.skill}' CV'de birebir bulunamadı; elle doğrula.")
    declared_hits = [m.skill for m in result.matched_skills if m.evidence_level == "beyan"]
    if declared_hits:
        warnings.append(
            "Şu eşleşmeler CV'de yok, yalnızca beyan: " + ", ".join(declared_hits)
            + ". İşveren göremez; kanıtlı proje olarak CV'ye eklenmeli."
        )
    for issue in check_bullets(result.tailored_cv_bullets, cv):
        warnings.append(f"CV maddesi [{issue.kind}]: {issue.detail} → \"{issue.bullet[:80]}\"")
    return warnings


def _check_interview(result: InterviewPrep, cv: dict, _: str) -> list[str]:
    gaps = [g for q in result.questions for g in q.evidence_gaps]
    return [f"STAR yanıtlarında doldurman gereken {len(gaps)} kanıt boşluğu var."] if gaps else []


def _check_radar(result: MarketRadar, cv: dict, _: str) -> list[str]:
    covered = {q.role_family for q in result.boolean_queries}
    markets = [q.market for q in result.boolean_queries]
    warnings = []
    missing = {"APM / Junior Product Owner", "Product Operations Specialist",
               "AI Integration Specialist / Solutions Engineer",
               "Technical Business Analyst / Systems Analyst",
               "Forward Deployed / Automation Specialist"} - covered
    if missing:
        warnings.append("Sorgusu olmayan rol aileleri: " + ", ".join(sorted(missing)))
    if markets and abs(markets.count("Global") - markets.count("Türkiye")) > 2:
        warnings.append(f"Pazar dengesi bozuk: Global {markets.count('Global')} / TR {markets.count('Türkiye')}")
    return warnings


CHECKS = {"analyze": _check_analysis, "interview": _check_interview, "radar": _check_radar,
          "tailor": lambda r, cv, _: verify_tailored(r, cv)}


def _system_blocks(mode: str, cv: dict) -> list[dict]:
    base = BASE_PROMPT.format(
        today=date.today().isoformat(), upcoming_start=(cv.get("yaklasan_pozisyon") or {}).get("baslangic", "—")
    )
    cv_block = f"<cv>\n{json.dumps(cv, ensure_ascii=False, indent=2)}\n</cv>"
    return [
        # Kurallar + CV modlar arasında sabit: önbelleğe alınır.
        {"type": "text", "text": f"{base}\n\n{cv_block}", "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": MODE_PROMPTS[mode]},
    ]


def run_mode(mode: str, user_input: str, client: Anthropic | None = None) -> EvaluationOutput:
    client = client or Anthropic()
    model_cls = MODE_MODELS[mode]
    cv = load_cv()
    tool = {
        "name": TOOL_NAME,
        "description": f"{mode} modu sonucunu yapılandırılmış olarak gönderir.",
        "input_schema": model_cls.model_json_schema(),
    }
    messages = [{"role": "user", "content": f"<girdi>\n{user_input.strip()}\n</girdi>"}]

    for attempt in range(2):
        response = client.messages.create(
            model=MODEL,
            max_tokens=8000,
            system=_system_blocks(mode, cv),
            tools=[tool],
            tool_choice={"type": "tool", "name": TOOL_NAME},
            messages=messages,
        )
        tool_use = next(b for b in response.content if b.type == "tool_use")
        try:
            result = model_cls.model_validate(tool_use.input)
            return EvaluationOutput(result, CHECKS[mode](result, cv, user_input))
        except ValidationError as e:
            if attempt == 1:
                raise
            messages += [
                {"role": "assistant", "content": response.content},
                {
                    "role": "user",
                    "content": [{
                        "type": "tool_result",
                        "tool_use_id": tool_use.id,
                        "is_error": True,
                        "content": f"Şema doğrulaması başarısız, düzeltip tekrar gönder:\n{e}",
                    }],
                },
            ]
    raise RuntimeError("unreachable")


def evaluate_job(job_text: str, client: Anthropic | None = None) -> EvaluationOutput[JobMatchResult]:
    return run_mode("analyze", job_text, client)
