-- Weekly futures positioning. mm_* = managed money (hedge funds, CTAs).
select
    market,
    cast(report_date as date)       as report_date,
    open_interest,
    prod_long,  prod_short,
    swap_long,  swap_short,
    mm_long,    mm_short,
    other_long, other_short,
    nonrept_long, nonrept_short
from {{ source('raw', 'cot') }}
where report_date is not null and report_date <> ''
