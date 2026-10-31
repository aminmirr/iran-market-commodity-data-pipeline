"""Metric sections. Each module registers its metrics with @registry.metric; import them here."""
from . import (  # noqa: F401  (imported for their @metric registrations)
    trend, premium, decomposition, correlation, ratios, forward, drawdowns, volume, capitulation,
    cot, advanced, base_metals, iran_equities, iran_funds, macro,
)
