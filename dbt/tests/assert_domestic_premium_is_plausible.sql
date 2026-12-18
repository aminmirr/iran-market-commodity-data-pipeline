-- A premium outside -50%..+100% is almost certainly a unit or data error, not a market move.
{{ config(severity='warn') }}
select asset_id, price_date, premium_pct
from {{ ref('fct_domestic_premium') }}
where premium_pct not between -0.5 and 1.0
