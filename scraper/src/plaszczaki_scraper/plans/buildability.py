"""One verdict for "is this plot building land?".

The answer is an OR over every source we have: the offer description, the
binding local plan, the general plan and a plan that is still in preparation.
A source that excludes building only produces ``no`` when no other source
confirms it, so an old MPZP zone can never hide an explicit "działka
budowlana" in the offer text.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Any, Literal

PlotBuildability = Literal["yes", "no", "unknown"]

#: Roles that still describe the parcel. An archived act is history, not a
#: statement about the current use.
_CURRENT_ROLES = frozenset({"binding", "project", "study"})


def _details(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _description_flag(facts: Mapping[str, Any] | None) -> bool | None:
    features = (facts or {}).get("features")
    if not isinstance(features, Mapping):
        return None
    value = features.get("building_plot")
    return value if isinstance(value, bool) else None


def plot_buildability(
    facts: Mapping[str, Any] | None,
    plans: Iterable[Mapping[str, Any]] = (),
) -> PlotBuildability:
    """Combine the description flag with every plan row into one value.

    ``yes`` wins as soon as any source says building land. Otherwise a
    binding plan or the description may explicitly say no; with neither
    signal the answer stays unknown instead of guessing.
    """
    flag = _description_flag(facts)
    if flag is True:
        return "yes"

    confirmed = False
    excluded = flag is False
    for plan in plans:
        role = str(plan.get("role") or "")
        if role not in _CURRENT_ROLES:
            continue
        category = _details(plan.get("details")).get("category")
        if category == "building":
            confirmed = True
        elif category == "open" and role == "binding":
            excluded = True

    if confirmed:
        return "yes"
    return "no" if excluded else "unknown"
