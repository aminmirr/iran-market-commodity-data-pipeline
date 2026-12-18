select
    symbol                          as source_key,
    cast(date as date)              as price_date,
    open,
    high,
    low,
    close,
    adj_close,
    cast(volume as bigint)          as volume,
    cast(fetched_at as timestamp)   as fetched_at
from {{ source('raw', 'global_prices') }}
where close is not null
