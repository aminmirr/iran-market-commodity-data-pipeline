-- Free-market dollar rate (IRR per USD) used to convert Rial prices to dollars.
select
    price_date,
    close as usd_irr
from {{ ref('int_daily_prices__unioned') }}
where asset_id = 'price_dollar_rl'
