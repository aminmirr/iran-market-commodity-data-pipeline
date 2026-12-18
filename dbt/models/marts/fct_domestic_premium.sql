-- How far Tehran gold and silver trade above (or below) the world price converted at the free-market dollar.
-- implied price per gram = world USD/oz / grams per oz * fineness * IRR per USD

with pairs (domestic_asset_id, world_asset_id, fineness) as (
    values
        ('geram18',    'ons',    0.750),
        ('silver_999', 'silver', 0.999)
),

prices as (
    select asset_id, price_date, close
    from {{ ref('int_daily_prices__unioned') }}
),

fx as (
    select * from {{ ref('int_fx__usd_irr_daily') }}
),

joined as (
    select
        pairs.domestic_asset_id                                  as asset_id,
        domestic.price_date,
        domestic.close                                           as domestic_price_irr,
        world.close                                              as world_price_usd_oz,
        fx.usd_irr,
        world.close / {{ var('troy_ounce_grams') }} * pairs.fineness * fx.usd_irr as implied_price_irr
    from pairs
    inner join prices as domestic
        on domestic.asset_id = pairs.domestic_asset_id
    inner join prices as world
        on world.asset_id = pairs.world_asset_id
       and world.price_date = domestic.price_date
    inner join fx
        on fx.price_date = domestic.price_date
)

select
    *,
    domestic_price_irr / implied_price_irr - 1 as premium_pct,
    avg(domestic_price_irr / implied_price_irr - 1) over (
        partition by asset_id order by price_date rows between 29 preceding and current row
    ) as premium_pct_30d_avg
from joined
