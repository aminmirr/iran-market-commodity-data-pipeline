from __future__ import annotations

import pytest

from common.assets import CONFIG_DIR, ConfigError, by_source, in_groups, load_assets

VALID = """
assets:
  - id: gold18
    name_fa: طلای ۱۸
    source: tgju
    symbol: geram18
    unit: IRR
    groups: [gold, domestic]
  - id: ons
    name_fa: انس
    source: tgju
    symbol: ons
    unit: USD
    groups: [gold, global]
"""


def write(tmp_path, text):
    p = tmp_path / "assets.yaml"
    p.write_text(text, encoding="utf-8")
    return p


def test_loads_valid_file(tmp_path):
    assets = load_assets(write(tmp_path, VALID))
    assert list(assets) == ["gold18", "ons"]
    assert assets["gold18"].groups == ("gold", "domestic")
    assert [a.id for a in in_groups(assets, ["global"])] == ["ons"]


def test_duplicate_id_names_entry(tmp_path):
    text = VALID.replace("id: ons", "id: gold18")
    with pytest.raises(ConfigError, match=r"entry 2.*id 'gold18'.*duplicate"):
        load_assets(write(tmp_path, text))


def test_unknown_source(tmp_path):
    text = VALID.replace("source: tgju", "source: tgjoo", 1)
    with pytest.raises(ConfigError, match=r"entry 1.*source 'tgjoo'"):
        load_assets(write(tmp_path, text))


def test_tgju_without_symbol(tmp_path):
    text = VALID.replace("    symbol: geram18\n", "", 1)
    with pytest.raises(ConfigError, match=r"entry 1.*symbol.*required"):
        load_assets(write(tmp_path, text))



def test_real_config_ids_and_sources():
    import re

    assets = load_assets(CONFIG_DIR / "assets.yaml")
    assert all(re.fullmatch(r"[a-z0-9_]+", i) for i in assets)
    counts = {src: len(by_source(assets, src)) for src in ("tgju", "yahoo", "cot", "tsetmc")}
    assert all(n > 0 for n in counts.values()), counts
    for aid in ["geram18", "silver_999", "price_dollar_rl", "ayar", "simin", "kahroba",
                "mesghal_fund", "lotus", "zar", "zarfam", "silva", "siglo", "silver_etf", "sian"]:
        assert aid in assets, aid
