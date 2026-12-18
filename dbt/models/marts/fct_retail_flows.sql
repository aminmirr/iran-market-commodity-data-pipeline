-- Individual-investor money flow per TSETMC instrument: who is buying, and how hard.
with flows as (
    select * from {{ ref('stg_tsetmc__client_flows') }}
),

assets as (
    select asset_id, source_key, asset_group
    from {{ ref('stg_registry__assets') }}
    where source = 'tsetmc'
),

daily as (
    select
        assets.asset_id,
        assets.asset_group,
        flows.trade_date,
        flows.real_buy_value - flows.real_sell_value as real_net_inflow_irr,
        -- buyer power: average ticket of an individual buyer vs an individual seller
        (flows.real_buy_value / nullif(flows.real_buyer_count, 0))
          / nullif(flows.real_sell_value / nullif(flows.real_seller_count, 0), 0) as buyer_power
    from flows
    inner join assets on assets.source_key = flows.source_key
)

select
    *,
    sum(real_net_inflow_irr) over (
        partition by asset_id order by trade_date rows between 19 preceding and current row
    ) as real_net_inflow_20d_irr
from daily
