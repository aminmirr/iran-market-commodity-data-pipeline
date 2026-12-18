-- `close` on TSETMC is the volume-weighted closing price; `last` is the final trade.
select
    cast(ins_code as varchar)       as source_key,
    cast(date as date)              as price_date,
    open,
    high,
    low,
    close,
    last                            as last_trade,
    yesterday                       as previous_close,
    volume,
    value                           as traded_value_irr,
    cast(trades as integer)         as trade_count
from {{ source('raw', 'ts_prices') }}
where close is not null and close > 0
