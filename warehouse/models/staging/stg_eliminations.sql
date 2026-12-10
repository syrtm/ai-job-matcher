-- Staging: günlük eleme nedenleri (gün × neden başına bir satır).
select
    try_cast(scan_date as date) as scan_date,
    reason,
    try_cast(n as integer)      as eliminated
from {{ source('raw', 'eliminations') }}