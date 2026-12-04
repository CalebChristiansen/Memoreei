"""Search weights: how much each kind of source counts in one search request.

The agent sets them, per request, through search_memoreei's ``weights`` argument; the
owner doesn't, and nothing is remembered between requests. Keys not in a request keep
DEFAULTS. A weight multiplies a result's fused score:

    1    normal (everything not listed)
    0.95 email, by default: slightly lower than chats
    0    left out of the search altogether

A key is a kind of source ("email"), an account or chat prefix ("email:you@example.com")
or one whole source, and the longest key that matches a result's source wins. "bulk" is
the one key that isn't a source: it applies to messages a connector marked
``"bulk": true`` (newsletters, notifications), on top of their source's weight.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

BULK = "bulk"
MAX_WEIGHT = 2.0
# Email a little below chats; bulk mail lower still (0.95 × 0.75 overall).
DEFAULTS: dict[str, float] = {"email": 0.95, BULK: 0.75}


class Weights:
    """DEFAULTS with one request's weights on top."""

    def __init__(self, requested: Mapping[str, Any] | None = None) -> None:
        self.values: dict[str, float] = dict(DEFAULTS)
        for key, value in (requested or {}).items():
            self.values[_key(key)] = _weight(key, value)
        self._sources = sorted((k for k in self.values if k != BULK), key=len, reverse=True)

    def applied(self) -> dict[str, float]:
        """The weights in force, for the result to show."""
        return dict(sorted(self.values.items()))

    def left_out(self) -> set[str]:
        """Source keys at 0: the search filter drops them before anything is ranked."""
        return {k for k in self._sources if self.values[k] == 0}

    @property
    def drops_bulk(self) -> bool:
        return self.values.get(BULK, 1.0) == 0

    def source_weight(self, source: str) -> float:
        for key in self._sources:
            if source == key or source.startswith(key + ":"):
                return self.values[key]
        return 1.0

    def of(self, source: str, metadata: Mapping[str, Any] | None) -> float:
        """What one message's score is multiplied by."""
        weight = self.source_weight(source)
        if metadata and metadata.get(BULK) is True:
            weight *= self.values.get(BULK, 1.0)
        return weight


def _key(key: Any) -> str:
    if not isinstance(key, str) or not key.strip():
        raise ValueError(f"weights keys are kinds of source ('email'), accounts or sources, "
                         f"not {key!r}.")
    key = key.strip()
    return key.lower() if ":" not in key else key  # kinds are lower case; sources as stored


def _weight(key: Any, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or math.isnan(value):
        raise ValueError(f"weights[{key!r}] must be a number from 0 to {MAX_WEIGHT:g}, "
                         f"not {value!r}.")
    if not 0 <= value <= MAX_WEIGHT:
        raise ValueError(f"weights[{key!r}] is {value:g}; it must be from 0 (leave out) "
                         f"to {MAX_WEIGHT:g}, with 1 normal.")
    return float(value)
