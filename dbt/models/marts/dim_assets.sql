with registry as (
    select * from {{ ref('stg_registry__assets') }}
),

coverage as (
    select
        asset_id,
        min(price_date) as first_price_date,
        max(price_date) as last_price_date,
        count(*)        as trading_days
    from {{ ref('int_daily_prices__unioned') }}
    group by asset_id
)

select
    registry.asset_id,
    registry.name_fa,
    registry.source,
    registry.source_key,
    registry.asset_group,
    registry.unit as currency,
    case when registry.source = 'cot' then 'weekly' else 'daily' end as frequency,
    coverage.first_price_date,
    coverage.last_price_date,
    coalesce(coverage.trading_days, 0) as trading_days
from registry
left join coverage using (asset_id)
