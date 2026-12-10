-- Staging: günlük taramalarda kod filtresini geçen ham adaylar.
-- Tipleri düzeltir, başvuru sayısını metinden çıkarır, aynı ilanın tekrarlarını teke indirir.
with source as (
    select * from {{ source('raw', 'candidates') }}
),

typed as (
    select
        try_cast(scan_date as date)                                    as scan_date,
        slug,
        url                                                             as job_url,
        company,
        title,
        location,
        try_cast(listed as date)                                        as listed_on,
        market,
        visa,
        applicants                                                      as applicants_raw,
        try_cast(regexp_extract(applicants, '(\d+)', 1) as integer)     as applicants,
        try_cast(required_years as integer)                             as required_years,
        nullif(seniority, '')                                           as seniority,
        source,
        try_cast(relevance as integer)                                  as relevance
    from source
    where url is not null
)

select *
from typed
-- Aynı ilan birden fazla günün listesinde olabilir: ilk görüldüğü günü tut.
qualify row_number() over (partition by job_url order by scan_date) = 1