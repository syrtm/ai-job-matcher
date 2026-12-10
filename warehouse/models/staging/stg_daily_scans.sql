-- Staging: günlük tarama özeti (gün başına bir satır).
select
    try_cast(scan_date as date)            as scan_date,
    try_cast(new_total as integer)         as new_jobs,
    try_cast(linkedin_requests as integer) as li_requests,
    try_cast(linkedin_429 as integer)      as li_rate_limited,
    try_cast(linkedin_skipped as integer)  as li_skipped_searches,
    try_cast(linkedin_timed_out as integer) as li_timed_out_searches,
    try_cast(linkedin_unread as integer)   as li_unread_details
from {{ source('raw', 'daily_scans') }}