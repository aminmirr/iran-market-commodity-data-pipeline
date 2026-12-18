{{
    config(
        materialized='incremental',
        unique_key=['asset_id', 'price_date'],
        incremental_strategy='delete+insert'
    )
}}

-- Daily close per asset with day-over-day returns, in the native currency and in USD.
-- Incremental: each run rebuilds only the last 7 days, reading 30 days back so the
-- previous close (lag) is available for every rebuilt row.

with prices as (
    select *
    from {{ ref('int_daily_prices__unioned') }}
    {% if is_incremental() %}
    where price_date >= (select max(price_date) - interval 30 day from {{ this }})
    {% endif %}
),

fx as (
    select * from {{ ref('int_fx__usd_irr_daily') }}
),

with_usd as (
    -- ASOF join: use the latest dollar rate on or before each price date (markets close on different days).
    select
        prices.*,
        fx.usd_irr,
        case
            when prices.currency = 'IRR' then prices.close / fx.usd_irr
            when prices.currency = 'USD' then prices.close
        end as close_usd
    from prices
    asof left join fx
        on prices.price_date >= fx.price_date
),

with_returns as (
    select
        asset_id,
        price_date,
        source,
        currency,
        open,
        high,
        low,
        close,
        volume,
        usd_irr,
        close_usd,
        close / lag(close) over w - 1         as return_1d,
        close_usd / lag(close_usd) over w - 1 as return_1d_usd
    from with_usd
    window w as (partition by asset_id order by price_date)
)

select * from with_returns
{% if is_incremental() %}
where price_date > (select max(price_date) - interval 7 day from {{ this }})
{% endif %}
