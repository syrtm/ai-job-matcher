from typing import Literal

from pydantic import BaseModel, Field, field_validator

RoleFamily = Literal[
    "APM / Junior Product Owner",
    "Product Operations Specialist",
    "AI Integration Specialist / Solutions Engineer",
    "Technical Business Analyst / Systems Analyst",
    "Forward Deployed / Automation Specialist",
    "Kapsam Dışı",
]


# ---------- MOD 1: İlan analizi ----------

class SkillMatch(BaseModel):
    skill: str
    evidence: str = Field(description="CV'deki kaynak: staj/proje/beceri adı")
    evidence_level: Literal["cv", "beyan"] = Field(
        description="cv: CV'de yazıyor; beyan: yalnızca aday beyanı, CV'de yok"
    )


class SeniorityFit(BaseModel):
    level: Literal["Uygun", "Esnetilebilir", "Engel"]
    blocker: bool = Field(description="Tam zamanlı yıl şartı karşılanmıyorsa True")
    required_years: int | None = Field(description="İlandaki minimum tam zamanlı yıl; yoksa null")
    analysis: str = Field(description="İlandaki ifadeyi alıntılayarak bariyer analizi")


class StrategicAngle(BaseModel):
    identity: Literal["Yazılımcı", "Otomasyoncu", "Ürüncü"]
    rationale: str


class JobMatchResult(BaseModel):
    match_score: int = Field(ge=0, le=100)
    recommendation: Literal["Başvur", "Koşullu Başvur", "Başvurma"]
    role_family: RoleFamily
    market_context: str = Field(description="Global Remote / Vize-Relokasyon / TR uyum durumu")
    seniority_fit: SeniorityFit
    matched_skills: list[SkillMatch]
    missing_skills: list[str]
    strategic_angle: StrategicAngle
    tailored_cv_bullets: list[str] = Field(min_length=3, max_length=3)
    custom_cover_letter: str = Field(description="En fazla 180 kelime, probleme odaklı")
    recruiter_dm: str = Field(max_length=300)

    @field_validator("custom_cover_letter")
    @classmethod
    def _max_180_words(cls, v: str) -> str:
        if len(v.split()) > 180:
            raise ValueError(f"custom_cover_letter {len(v.split())} kelime; en fazla 180 olmalı")
        return v


# ---------- Tam CV uyarlama ----------

class TailoredEntry(BaseModel):
    org: str = Field(description="cv_ground_truth'taki kurum adının başı (ör. 'Acme')")
    bullets: list[str] = Field(default_factory=list, description="Kaynak maddelerden seçilmiş/yeniden yazılmış 2-4 madde")
    condensed: str | None = Field(default=None, description="Alakasız staj için tek satırlık özet; bullets boş kalır")


class TailoredProject(BaseModel):
    name: str = Field(description="cv_ground_truth'taki proje adının başı")
    text: str


class SkillGroup(BaseModel):
    group: str
    items: list[str]


class JDKeyword(BaseModel):
    term: str
    weight: int = Field(ge=1, le=3, description="3: zorunlu nitelik, 2: görev tanımı, 1: artı")
    aliases: list[str] = Field(default_factory=list)


class TailoredCV(BaseModel):
    target_title: str = Field(max_length=38, description="Başlıkta isim yanında, ≤38 karakter: 'Computer Engineer · <odak>' / 'Bilgisayar Mühendisi · <odak>'; ilan unvanı değil")
    profile: str
    experience: list[TailoredEntry]
    projects: list[TailoredProject]
    skills: list[SkillGroup] = Field(min_length=2, max_length=3)
    jd_keywords: list[JDKeyword] = Field(min_length=10)

    @field_validator("profile")
    @classmethod
    def _profile_len(cls, v: str) -> str:
        if len(v.split()) > 95:
            raise ValueError(f"profile {len(v.split())} kelime; en fazla 95")
        return v


# ---------- MOD 2: Mülakat koçluğu ----------

class Pitfall(BaseModel):
    trap: str
    why_it_kills_offer: str
    fix: str


class StarAnswer(BaseModel):
    type: Literal["Behavioral", "Case", "Technical"]
    question: str
    situation: str
    task: str
    action: str
    result: str
    source_refs: list[str] = Field(description="Yanıtın dayandığı CV öğeleri")
    evidence_gaps: list[str] = Field(
        description="Yanıtı güçlendirmek için adayın doldurması gereken, CV'de olmayan bilgiler (metrik vb.)"
    )


class InterviewPrep(BaseModel):
    pitfalls: list[Pitfall] = Field(min_length=3, max_length=3)
    upcoming_role_positioning: str
    questions: list[StarAnswer] = Field(min_length=3, max_length=3)


# ---------- MOD 3: Pazar radarı ----------

class BooleanQuery(BaseModel):
    platform: str
    market: Literal["Global", "Türkiye"]
    role_family: RoleFamily
    query: str


class NicheArea(BaseModel):
    area: str
    why_fit: str = Field(description="CV'deki hangi kanıtla kesişiyor")
    competition_note: str
    evidence_gaps: list[str]


class MarketRadar(BaseModel):
    boolean_queries: list[BooleanQuery]
    niche_areas: list[NicheArea]
