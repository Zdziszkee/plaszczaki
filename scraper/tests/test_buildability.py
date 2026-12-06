from plaszczaki_scraper.plans.buildability import plot_buildability


def _facts(building_plot: bool | None) -> dict:
    return {"version": "facts-v1", "features": {"building_plot": building_plot}}


def _plan(kind: str, role: str, category: str | None) -> dict:
    details = {} if category is None else {"category": category}
    return {"kind": kind, "role": role, "details": details}


def test_no_source_keeps_unknown() -> None:
    assert plot_buildability(None) == "unknown"
    assert plot_buildability(_facts(None)) == "unknown"


def test_description_is_a_source() -> None:
    assert plot_buildability(_facts(True)) == "yes"
    assert plot_buildability(_facts(False)) == "no"


def test_any_positive_source_wins_over_a_negative_one() -> None:
    mpzp_open = [_plan("mpzp", "binding", "open")]
    assert plot_buildability(_facts(True), mpzp_open) == "yes"
    assert plot_buildability(_facts(False), [_plan("pog", "binding", "building")]) == "yes"


def test_binding_plan_can_exclude_building() -> None:
    assert plot_buildability(_facts(None), [_plan("mpzp", "binding", "open")]) == "no"
    assert plot_buildability(_facts(None), [_plan("pog", "binding", "open")]) == "no"


def test_plan_in_progress_counts_as_a_positive_source() -> None:
    assert plot_buildability(None, [_plan("pog", "project", "building")]) == "yes"
    assert plot_buildability(None, [_plan("mpzp", "project", "building")]) == "yes"


def test_project_zone_does_not_exclude() -> None:
    assert plot_buildability(None, [_plan("pog", "project", "open")]) == "unknown"


def test_archived_plan_is_not_a_source() -> None:
    assert plot_buildability(None, [_plan("mpzp", "archived", "building")]) == "unknown"


def test_details_may_be_json_text() -> None:
    plan = {"kind": "mpzp", "role": "binding", "details": '{"category": "building"}'}
    assert plot_buildability(None, [plan]) == "yes"
    broken = {"kind": "mpzp", "role": "binding", "details": "{"}
    assert plot_buildability(None, [broken]) == "unknown"
