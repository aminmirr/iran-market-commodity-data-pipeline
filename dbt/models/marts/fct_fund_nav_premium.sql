-- Exchange-traded funds on TSETMC: market price vs redemption NAV. A positive premium means buyers pay above NAV.
with nav as (
    select * from {{ ref('stg_tsetmc__fund_nav') }}
),

prices as (
    select * from {{ ref('stg_tsetmc__daily_prices') }}
),

assets as (
    select asset_id, source_key, asset_group
    from {{ ref('stg_registry__assets') }}
    where source = 'tsetmc'
)

select
    assets.asset_id,
    assets.asset_group,
    nav.nav_date,
    prices.close                               as market_price_irr,
    nav.nav_redemption                         as nav_irr,
    prices.close / nav.nav_redemption - 1      as premium_pct
from nav
inner join prices
    on prices.source_key = nav.source_key
   and prices.price_date = nav.nav_date
inner join assets
    on assets.source_key = nav.source_key
