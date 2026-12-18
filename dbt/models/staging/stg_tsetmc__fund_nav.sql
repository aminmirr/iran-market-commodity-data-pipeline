select
    cast(ins_code as varchar)       as source_key,
    cast(date as date)              as nav_date,
    nav_redemption,
    nav_subscription
from {{ source('raw', 'ts_fund_nav') }}
where nav_redemption > 0
