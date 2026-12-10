-- Fact: başvuru başına bir satır. Başvuru + ATS puanı + ilan bilgisi.
with applications as (
    select * from {{ ref('stg_applications') }}
),

ats as (
    select * from {{ ref('stg_ats_scores') }}
),

candidates as (
    select * from {{ ref('stg_candidates') }}
)

select
    a.application_id,
    a.prepared_on,
    a.applied_on,
    a.company,
    a.role,
    a.market_group,
    a.source_channel,
    a.status,
    a.is_applied,
    a.is_positive,
    a.is_rejected,
    a.was_viewed,
    coalesce(s.ats_score, a.ats_score)              as ats_score,
    s.base_score,
    s.uplift,
    c.listed_on,
    c.applicants,
    c.required_years,
    date_diff('day', c.listed_on, a.prepared_on)    as listing_age_days
from applications a
left join ats s        on a.slug = s.slug
left join candidates c on a.job_url = c.job_url