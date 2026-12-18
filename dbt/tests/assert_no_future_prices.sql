-- A daily bar dated after today means a timezone or parsing bug in a collector.
select asset_id, price_date
from {{ ref('fct_daily_prices') }}
where price_date > current_date
