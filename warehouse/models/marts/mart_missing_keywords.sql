-- Mart: "CV'lerimde en sık hangi beceri eksik kalıyor?" Her CV'nin eksik listesini satırlara açar.
with ats as (
    select slug, missing_json
    from {{ ref('stg_ats_scores') }}
),

exploded as (
    select
        slug,
        unnest(from_json(missing_json, '["VARCHAR"]')) as keyword_raw
    from ats
),

cleaned as (
    select distinct
        slug,
        lower(trim(keyword_raw)) as keyword
    from exploded
),

mapped as (
    -- Farklı yazılışları tek kavrama indir (seeds/keyword_synonyms.csv)
    select distinct
        c.slug,
        coalesce(s.canonical, c.keyword) as keyword
    from cleaned c
    left join {{ ref('keyword_synonyms') }} s
        on c.keyword = s.raw_keyword
)

select
    keyword,
    count(*)                                                   as cv_count,
    round(100.0 * count(*) / (select count(*) from ats), 1)    as pct_of_cvs
from mapped
group by keyword
order by cv_count desc