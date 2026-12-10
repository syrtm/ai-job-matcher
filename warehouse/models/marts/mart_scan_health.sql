-- Mart: "Tarama her gün sağlıklı çalıştı mı, ilanlar nerede eleniyor?"
with scans as (
    select * from {{ ref('stg_daily_scans') }}
),

elim as (
    -- Pivot: her eleme nedenini ayrı bir kolona çevir
    select
        scan_date,
        sum(eliminated)                                       as eliminated_total,
        sum(eliminated) filter (where reason = 'deneyim')     as elim_experience,
        sum(eliminated) filter (where reason = 'unvan')       as elim_title,
        sum(eliminated) filter (where reason = 'vize')        as elim_visa,
        sum(eliminated) filter (where reason = 'gorulmus')    as elim_already_seen
    from {{ ref('stg_eliminations') }}
    group by scan_date
)

select
    s.scan_date,
    s.new_jobs,
    s.li_requests,
    s.li_rate_limited,
    round(100.0 * s.li_rate_limited / nullif(s.li_requests, 0), 1) as li_rate_limited_pct,
    s.li_skipped_searches,
    s.li_timed_out_searches,
    e.eliminated_total,
    e.elim_experience,
    e.elim_title,
    e.elim_visa,
    e.elim_already_seen,
    -- Sağlık bayrağı: arama atlandıysa ya da süre dolduysa o gün eksik tarandı
    coalesce(s.li_skipped_searches, 0) + coalesce(s.li_timed_out_searches, 0) > 0 as had_gaps
from scans s
left join elim e using (scan_date)
order by s.scan_date desc