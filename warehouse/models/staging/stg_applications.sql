-- Staging: tek kaynak tablo, tek sorumluluk. Kolon adlarını İngilizceleştirir, tipleri düzeltir,
-- kanal ve sonuç bayraklarını türetir. Burada join ve agregasyon YOK.
with source as (
    select * from {{ source('raw', 'applications') }}
),

renamed as (
    select
        cast(id as integer)                          as application_id,
        try_cast(hazirlanma as date)                 as prepared_on,
        try_cast(nullif(basvuru_tarihi, '') as date) as applied_on,
        try_cast(son_guncelleme as date)             as last_updated_on,
        sirket                                       as company,
        rol                                          as role,
        link                                         as job_url,
        pazar                                        as market,
        kaynak                                       as source_raw,
        durum                                        as status,
        nullif(slug, '')                             as slug,
        try_cast(nullif(ats, '') as integer)         as ats_score,
        notlar                                       as notes
    from source
)

select
    *,
    -- Kaynak metni serbest yazılmış ("LinkedIn (boolean arama)", "Gemini (Workable)" ...): kanala indir.
    case
        when source_raw ilike 'linkedin%'                       then 'LinkedIn'
        when source_raw ilike '%kariyer%'                       then 'kariyer.net'
        when source_raw ilike 'gemini%'                         then 'Gemini'
        when regexp_matches(lower(source_raw), 'greenhouse|lever|ashby|workable|smartrecruiters|recruitee|ats') then 'ATS board'
        when regexp_matches(lower(source_raw), 'youthall|coderspace|techcareer')  then 'Grad platforms'
        else 'Other'
    end                                                         as source_channel,
    status in ('dönüş', 'mülakat', 'teklif')                    as is_positive,
    status = 'red'                                              as is_rejected,
    status in ('başvuruldu', 'dönüş', 'mülakat', 'teklif', 'red') as is_applied,  -- kapandı/vazgeçildi: başvuru yapılmadı
    coalesce(notes ilike '%görüntülendi%', false)               as was_viewed, 
    case
        when market ilike '%remote%' then 'Remote'
        when market = 'TR' then 'TR'
        when market = 'Kamu' then 'Kamu'
        else 'Global'
    end                                                         as market_group
from renamed
