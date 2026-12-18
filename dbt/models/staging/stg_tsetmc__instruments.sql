select
    cast(ins_code as varchar)       as source_key,
    ticker,
    name                            as name_fa,
    category
from {{ source('raw', 'ts_instruments') }}
