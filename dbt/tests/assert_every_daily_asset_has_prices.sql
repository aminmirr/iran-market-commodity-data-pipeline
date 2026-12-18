-- Every daily series in the registry should reach the fact table; a missing one means a broken join or collector.
select asset_id
from {{ ref('dim_assets') }}
where frequency = 'daily'
  and trading_days = 0
