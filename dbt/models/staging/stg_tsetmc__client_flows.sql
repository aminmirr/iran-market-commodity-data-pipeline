-- Real = individual investors, legal = institutions. Values are in IRR.
select
    cast(ins_code as varchar)       as source_key,
    cast(date as date)              as trade_date,
    real_buy_value,
    real_sell_value,
    legal_buy_value,
    legal_sell_value,
    cast(real_buy_count as integer)  as real_buyer_count,
    cast(real_sell_count as integer) as real_seller_count
from {{ source('raw', 'ts_client_type') }}
