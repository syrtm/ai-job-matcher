-- Mart: iş sorusu "Hangi kanal ve pazar bana gerçekten dönüş getiriyor?"
select
    source_channel,
    market,
    count(*)                                          as packages,
    count(*) filter (where is_applied)                as applied,
    count(*) filter (where was_viewed)                as viewed,
    count(*) filter (where is_positive)               as positive,
    count(*) filter (where is_rejected)               as rejected,
    round(100.0 * count(*) filter (where is_positive)
          / nullif(count(*) filter (where is_applied), 0), 1) as positive_rate_pct,
    round(avg(ats_score), 1)                          as avg_ats
from {{ ref('stg_applications') }}
group by 1, 2
order by positive desc, applied desc
