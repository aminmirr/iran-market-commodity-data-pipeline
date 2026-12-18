-- Every daily close from every price source, keyed by registry asset_id.
with registry as (
    select * from {{ ref('stg_registry__assets') }}
),

tgju as (
    select source_key, price_date, open, high, low, close, cast(null as double) as volume
    from {{ ref('stg_tgju__daily_prices') }}
),

yahoo as (
    select source_key, price_date, open, high, low, close, cast(volume as double) as volume
    from {{ ref('stg_yahoo__daily_prices') }}
),

tsetmc as (
    select source_key, price_date, open, high, low, close, volume
    from {{ ref('stg_tsetmc__daily_prices') }}
),

unioned as (
    select 'tgju'   as source, * from tgju
    union all
    select 'yahoo'  as source, * from yahoo
    union all
    select 'tsetmc' as source, * from tsetmc
)

select
    registry.asset_id,
    unioned.price_date,
    unioned.source,
    registry.unit as currency,
    unioned.open,
    unioned.high,
    unioned.low,
    unioned.close,
    unioned.volume
from unioned
inner join registry
    on registry.source = unioned.source
   and registry.source_key = unioned.source_key
