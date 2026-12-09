"""CV maddelerinde sahiplik şişirmesini yakalar.

Her üretilmiş maddeyi cv_ground_truth.json'daki en yakın kaynak maddeye eşler ve
kaynağın sahiplik seviyesinin izin vermediği fiilleri işaretler. Fiil kaynak
metnin kendisinde geçiyorsa (ör. EmbryoAI: "Managed data preprocessing") izinlidir.
"""
import html
import json
import re
from dataclasses import dataclass
from pathlib import Path

LEADERSHIP = r"led|lead|leading|spearhead\w*|direct(?:ed|ing)|head(?:ed|ing)|own(?:ed|ing)?|drove|drive|driving|single-handedly|solely|independently"
DELIVERY = r"manag\w*|built|build\w*|design\w*|develop\w*|deliver\w*|implement\w*|creat\w*|launch\w*|architect\w*|coordinat\w*|ran|run|running|establish\w*|automat\w*"
SUPPORT_WORK = r"prepar\w*|document\w*|maintain\w*|clean\w*|organiz\w*|analy[sz]\w*|evaluat\w*|map\w*|monitor\w*"

FORBIDDEN = {
    "dogrudan": None,
    "ortak": re.compile(rf"\b({LEADERSHIP})\b", re.I),
    "destek": re.compile(rf"\b({LEADERSHIP}|{DELIVERY})\b", re.I),
    "gozlem": re.compile(rf"\b({LEADERSHIP}|{DELIVERY}|{SUPPORT_WORK})\b", re.I),
}
TEAM_CLAIM = re.compile(r"\b(led|managed|mentored|supervised|coached)\b[^.;]{0,40}\b(team|engineers|interns|people)\b", re.I)

STOP = set("""the and for with from into that this their across using ensure ensuring team teams based
data product products project business technical support supported assisted daily structured process
processes development developed during program real world scalable complex user users into clear""".split())
ORG_STOP = set("""ai-driven product logistics optimization development clinical decision support project graduation
automated data information security workflow computer vision technology general directorate state hydraulic
works social intern inc. lda. a.ş. ve teknoloji eğitim gov. b.sc. privacy""".split())


@dataclass
class Source:
    org: str
    text: str
    level: str
    aliases: set[str]


@dataclass
class Issue:
    bullet: str
    kind: str
    detail: str
    source: Source | None = None


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-zçğıöşü0-9][a-zçğıöşü0-9\-]+", text.casefold()) if len(w) > 3 and w not in STOP}


def _evidence_tokens(text: str) -> set[str]:
    """Beceri kanıtı için gevşek kök eşleme: kelimenin ilk 5 harfi."""
    return {w[:5] for w in re.findall(r"[a-zçğıöşü0-9]+", text.casefold()) if len(w) > 2 and w not in STOP}


def _aliases(name: str) -> set[str]:
    return {w for w in re.findall(r"[a-zçğıöşü0-9\-]+", name.casefold()) if len(w) >= 3 and w not in ORG_STOP}


def load_sources(cv: dict) -> list[Source]:
    sources = []
    for s in cv.get("stajlar", []):
        for m in s.get("maddeler", []):
            sources.append(Source(s["kurum"], m["metin"], m["sahiplik"], _aliases(s["kurum"])))
    for p in cv.get("projeler", []):
        sources.append(Source(p["ad"], p["metin"], p["sahiplik"], _aliases(p["ad"])))
        for d in p.get("detaylar", []):
            sources.append(Source(p["ad"], d["metin"], d["sahiplik"], _aliases(p["ad"])))
    return sources


def _best_source(bullet: str, sources: list[Source]) -> tuple[Source | None, float]:
    b_tok = _tokens(bullet)
    if not b_tok:
        return None, 0.0
    low = bullet.casefold()
    best, best_score = None, 0.0
    for s in sources:
        score = len(b_tok & _tokens(s.text)) / len(b_tok)
        if any(a in low for a in s.aliases):
            score += 0.3
        if score > best_score:
            best, best_score = s, score
    return best, best_score


def check_bullets(bullets: list[str], cv: dict, min_match: float = 0.25) -> list[Issue]:
    sources = load_sources(cv)
    issues: list[Issue] = []
    for b in bullets:
        src, score = _best_source(b, sources)
        if src is None or score < min_match:
            issues.append(Issue(b, "kaynaksız", f"CV'de karşılığı bulunamadı (benzerlik {score:.2f})"))
            continue
        src_low = src.text.casefold()
        pattern = FORBIDDEN[src.level]
        if pattern:
            bad = sorted({m.group(0).lower() for m in pattern.finditer(b)
                          if not re.search(rf"\b{re.escape(m.group(0).lower())}\b", src_low)})
            if bad:
                issues.append(Issue(b, "sahiplik", f"kaynak '{src.level}' iken {', '.join(bad)} kullanılmış", src))
        team = TEAM_CLAIM.search(b)
        if team and not TEAM_CLAIM.search(src.text):
            issues.append(Issue(b, "ekip_iddiası", f"'{team.group(0)}' kaynakta yok", src))
        if src.level == "ortak" and not re.search(r"\bco-|\bwith (an?|the)\b|\bcross-functional\b|\bteam\b|\bjoint", b, re.I):
            issues.append(Issue(b, "ortaklık_silinmiş", "kaynak ortak iş; 'co-' / 'with a team' ifadesi korunmalı", src))
    return issues


def extract_bullets(path: Path) -> list[str]:
    """md/txt/html satır maddelerini veya JobMatchResult JSON'undaki tailored_cv_bullets'ı okur."""
    raw = path.read_text(encoding="utf-8")
    if path.suffix == ".json":
        return json.loads(raw).get("tailored_cv_bullets", [])
    if path.suffix in (".html", ".htm"):
        items = re.findall(r"<li[^>]*>(.*?)</li>", raw, re.S | re.I)
        return [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", i))).strip() for i in items]
    return [re.sub(r"^\s*[-*•]\s+", "", line).strip() for line in raw.splitlines() if re.match(r"^\s*[-*•]\s+", line)]
