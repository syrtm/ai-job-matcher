"""Uyarlanmış CV'nin doğrulanması ve ATS anahtar kelime puanı.

Puan, ilandan çıkarılan ağırlıklı anahtar kelimelerin (jd_keywords) son CV
metninde geçme oranıdır: Σ ağırlık(bulunan) / Σ ağırlık(tümü) × 100. Jobscan vb.
ticari skorlarla birebir karşılaştırılamaz; aynı ilan için iki CV'yi kıyaslamak içindir.
"""
import json
import re

from src.models import JDKeyword, TailoredCV
from src.profile import ENGLISH_PROOF
from src.ownership import _evidence_tokens, check_bullets

NUM = re.compile(r"\d[\d,.]*")
TITLE_PREFIX = {"en": "Computer Engineer", "tr": "Bilgisayar Mühendisi"}


def _evidence_text(cv: dict) -> str:
    skip = {"_meta", "beceriler", "yaklasan_pozisyon"}
    text = json.dumps({k: v for k, v in cv.items() if k not in skip}, ensure_ascii=False)
    return text + json.dumps(cv["beceriler"]["cv_kanitli"], ensure_ascii=False)


def _norm_num(n: str) -> str:
    n = n.rstrip(".,")
    if re.fullmatch(r"\d+,\d{1,2}", n):  # Türkçe ondalık: 1,5 → 1.5
        n = n.replace(",", ".")
    n = re.sub(r"(?<=\d)\.(?=\d{3}(?!\d))", "", n)  # Türkçe binlik: 17.000 → 17000
    return n.replace(",", "")


# Türkçe metinde kelime örtüşmesiyle kaynak eşleme yapılamaz (kaynak İngilizce); bunun yerine
# kaynakta hiç olmayan sahiplik/liderlik iddiaları işaretlenir. Kalan kontrol elle yapılır.
TR_OWNERSHIP = re.compile(r"yönettim|yönetti\b|liderlik ett|önderlik|ekibi yönet|ekip lideri|sorumlusu oldum|tek başıma", re.I)


# 2026-11-11: <şirket> Türkçe CV'si İngilizce gövdeyle gönderildi. İki kaynak: (1) uyarlama metni
# İngilizce yazılmıştı, (2) proje/kurum adı Türkçe başlıkla eşleşmeyince render İngilizce kaynak metni basıyordu.
EN_HINT = re.compile(r"\b(the|and|with|for|of|to|in|across|from|into|using|analyzed|designed|built|mapped|tracked|"
                     r"developed|owned|wrote|defined|managed|co-designed|cleaned|compared|followed|organized|graduate)\b")


def _unmatched_names(t: TailoredCV, cv: dict, lang: str) -> list[str]:
    """render_cv._match ile aynı kural: yerelleştirilmiş ad, uyarlamadaki adla başlamalı. Eşleşmezse
    render uyarlanmış metin yerine kaynak (İngilizce) metni basar."""
    from src.render_cv import localize
    loc = localize(cv, lang)
    out = []
    checks = [(p.name, loc["projeler"], "ad", "proje") for p in t.projects] + \
             [(e.org, loc["stajlar"], "kurum", "kurum") for e in t.experience]
    for name, pool, key, kind in checks:
        if not any(x[key].casefold().startswith(name.casefold()) for x in pool):
            out.append(f"[dil] {kind} adı '{name}' Türkçe başlıkla eşleşmiyor (adaylar: "
                       f"{', '.join(x[key][:30] for x in pool)}); kaynak İngilizce metin basılır")
    return out


def verify(t: TailoredCV, cv: dict, lang: str = "en") -> list[str]:
    issues: list[str] = []
    # 2026-11-30 (kullanıcı): başlık isim yanında unvan gibi duruyor; "<Ad Soyad>  Satış Operasyon Uzmanı" sahip
    # olunmayan bir unvanı iddia ediyor ve aynı şirkete farklı unvanlı CV'ler gidiyordu (<şirket> "Ürün Uzmanı" /
    # "İK Dönüşüm Uzmanı"). Başlık her zaman gerçek kimlik + ilana göre odak alanı: "Bilgisayar Mühendisi · İş Analizi".
    prefix = TITLE_PREFIX["tr" if lang == "tr" else "en"]
    if not t.target_title.startswith(prefix + " · "):
        issues.append(f"[başlık] target_title '{prefix} · <odak alanı>' biçiminde olmalı (ilan unvanı değil): '{t.target_title}'")
    evidence = _evidence_text(cv)
    evidence_nums = {_norm_num(n) for n in NUM.findall(evidence)}

    lines = [b for e in t.experience for b in e.bullets] + [p.text for p in t.projects]
    if lang == "en":
        for i in check_bullets(lines, cv):
            issues.append(f"[{i.kind}] {i.detail} → {i.bullet}")
        for e in t.experience:
            if e.condensed:
                for i in check_bullets([e.condensed], cv, min_match=0.15):
                    issues.append(f"[{i.kind}] {i.detail} → {e.condensed}")
    else:
        for line in [t.profile, *lines, *(e.condensed or "" for e in t.experience),
                     *(s for g in t.skills for s in g.items)]:
            if m := TR_OWNERSHIP.search(line):
                issues.append(f"[sahiplik] '{m.group(0)}' kaynakta yok → {line}")
            if len(set(EN_HINT.findall(line.casefold()))) >= 2:
                issues.append(f"[dil] Türkçe CV'de İngilizce metin → {line[:90]}")
        issues += _unmatched_names(t, cv, lang)

    full = " ".join([t.target_title, t.profile, *lines, *(e.condensed or "" for e in t.experience),
                     *(s for g in t.skills for s in g.items)])
    for n in sorted({_norm_num(n) for n in NUM.findall(full)} - evidence_nums):
        issues.append(f"[uydurma_rakam] '{n}' kaynakta yok")
    low = full.casefold()
    for group in cv["beceriler"]["beyan_cv_disi"].values():
        if isinstance(group, list):
            for term in group:
                if re.search(rf"\b{re.escape(term.casefold())}\b", low):
                    issues.append(f"[beyan] '{term}' CV'de kanıtsız; kullanılamaz")
    # 2026-11-30: 77 pakette dil seviyesi kanıttan yüksek yazılmıştı; seviye yalnızca profildeki dil kanıtıyla yazılır.
    if ENGLISH_PROOF and re.search(r"\b(c1|c2)\b", low):
        issues.append(f"[dil_seviyesi] İngilizce seviyesi C1/C2 yazılamaz; kanıt '{ENGLISH_PROOF}'")

    if lang != "en":
        return issues
    ev_tokens = _evidence_tokens(evidence)
    for g in t.skills:
        for s in g.items:
            toks = _evidence_tokens(s)
            if toks and len(toks & ev_tokens) / len(toks) < 0.6:
                issues.append(f"[beceri_kanıtsız] '{s}'")
    return issues


def _fold(s: str) -> str:
    """Türkçe güvenli küçük harf: Python 'İ'.casefold() == 'i̇' (noktalı) üretir ve 'iletişim' ile eşleşmez."""
    return s.replace("İ", "i").casefold()


def _present(term: str, text: str) -> bool:
    t = re.escape(_fold(term)).replace(r"\ ", r"[\s\-/]+")
    return re.search(rf"(?<![a-z0-9]){t}(?:s|es)?(?![a-z0-9])", text) is not None


def ats_score(cv_text: str, keywords: list[JDKeyword]) -> tuple[int, list[JDKeyword], list[JDKeyword]]:
    text = re.sub(r"\s+", " ", _fold(cv_text))
    hit = [k for k in keywords if any(_present(x, text) for x in [k.term, *k.aliases])]
    miss = [k for k in keywords if k not in hit]
    total = sum(k.weight for k in keywords)
    return round(100 * sum(k.weight for k in hit) / total), hit, miss
