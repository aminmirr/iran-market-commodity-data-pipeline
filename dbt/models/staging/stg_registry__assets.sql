select
    asset_id,
    name_fa,
    source,
    source_key,
    nullif(unit, '')  as unit,
    asset_group
from {{ source('raw', 'assets') }}
