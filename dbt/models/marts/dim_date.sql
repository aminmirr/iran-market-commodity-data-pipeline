-- One row per calendar day across the price history, with the two market calendars that matter here.
with bounds as (
    select min(price_date) as start_date, max(price_date) as end_date
    from {{ ref('int_daily_prices__unioned') }}
),

spine as (
    select cast(unnest(generate_series(start_date, end_date, interval 1 day)) as date) as date_day
    from bounds
)

select
    date_day,
    extract(year from date_day)       as year,
    extract(quarter from date_day)    as quarter,
    extract(month from date_day)      as month,
    date_trunc('week', date_day)::date  as week_start,
    date_trunc('month', date_day)::date as month_start,
    dayname(date_day)                 as day_name,
    isodow(date_day) between 1 and 5  as is_us_trading_day,     -- Mon-Fri (holidays not modelled)
    isodow(date_day) in (6, 7, 1, 2, 3) as is_tehran_trading_day -- Sat-Wed on TSETMC
from spine
