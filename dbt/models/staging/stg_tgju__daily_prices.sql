-- One row per TGJU symbol and day. TGJU sometimes leaves open/high/low empty: fall back to close.
select
    symbol                          as source_key,
    cast(date as date)              as price_date,
    coalesce(open, close)           as open,
    coalesce(high, close)           as high,
    coalesce(low, close)            as low,
    close,
    cast(fetched_at as timestamp)   as fetched_at
from {{ source('raw', 'prices') }}
where close is not null
