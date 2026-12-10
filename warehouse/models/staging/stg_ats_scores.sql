-- Staging: her uyarlanmış CV'nin ATS puanı. Dosya adı (cv_stem) başvurudaki slug ile aynıdır.
with source as (
    select * from {{ source('raw', 'ats_scores') }}
),

typed as (
    select
        cv_stem                                         as slug,
        try_cast(score as integer)                      as ats_score,
        try_cast(base_score as integer)                 as base_score,
        try_cast(score as integer)
          - try_cast(base_score as integer)             as uplift,
        json_array_length(missing_json)                 as missing_count,
        missing_json,
        try_cast(file_mtime as timestamp)               as scored_at
    from source
)

select *
from typed
-- Aynı CV iki klasörde olabiliyor (ör. kariyernet-genel): en son puanlananı tut.
qualify row_number() over (partition by slug order by scored_at desc) = 1