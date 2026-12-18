-- Managed-money (speculator) net position per futures market, and how extreme it is versus the last 3 years.
with cot as (
    select * from {{ ref('stg_cftc__cot_positions') }}
),

net as (
    select
        market,
        report_date,
        open_interest,
        mm_long,
        mm_short,
        mm_long - mm_short                              as mm_net,
        (mm_long - mm_short) / open_interest::double    as mm_net_pct_oi
    from cot
)

select
    *,
    mm_net - lag(mm_net) over (partition by market order by report_date) as mm_net_change_1w,
    (mm_net - avg(mm_net) over w3y) / nullif(stddev_samp(mm_net) over w3y, 0) as mm_net_zscore_3y
from net
window w3y as (partition by market order by report_date rows between 155 preceding and current row)
