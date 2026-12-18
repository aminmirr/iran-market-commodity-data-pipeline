-- Month-end close and monthly return per asset, in native currency and USD. Built for dashboards.
with month_end as (
    select
        asset_id,
        date_trunc('month', price_date)::date as month_start,
        arg_max(close, price_date)            as close,
        arg_max(close_usd, price_date)        as close_usd,
        count(*)                              as trading_days
    from {{ ref('fct_daily_prices') }}
    group by 1, 2
)

select
    month_end.*,
    close / lag(close) over w - 1         as return_month,
    close_usd / lag(close_usd) over w - 1 as return_month_usd
from month_end
window w as (partition by asset_id order by month_start)
