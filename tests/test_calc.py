from datetime import date
from decimal import Decimal

import pytest

import calc


def test_acceptance_percent_and_deviation():
    rows, total, excluded = calc.build_report([(1, "А", 1)], {1: 10_000_000}, {1: 8_000_000},
                                              "2026-04", date(2026, 4, 30))
    assert rows[0]["percent"] == 80 and rows[0]["deviation"] == -2_000_000
    assert calc.fmt_percent(rows[0]["percent"]) == "80,00\xa0%"


def test_acceptance_forecast():
    assert calc.forecast(3_000_000, "2026-04", date(2026, 4, 10)) == 9_000_000
    assert calc.forecast(3_000_000, "2026-04", date(2026, 5, 1)) == 3_000_000  # месяц завершён
    assert calc.forecast(0, "2026-04", date(2026, 3, 31)) is None  # будущий месяц


def test_no_plan_and_zero_plan_excluded_from_total():
    rows, total, excluded = calc.build_report(
        [(1, "А", 1), (2, "Б", 1), (3, "В", 1)], {1: 100, 2: 0}, {1: 50, 2: 70, 3: 999},
        "2026-04", date(2026, 4, 30))
    assert total["percent"] == 50
    assert {r["name"] for r in excluded} == {"Б", "В"}
    b, v = (next(r for r in rows if r["name"] == n) for n in "БВ")
    assert b["deviation"] == 70 and b["percent"] is None
    assert v["plan"] is None and v["deviation"] is None


@pytest.mark.parametrize("text,kop", [("100 000,50", 10_000_050), ("0", 0), ("1.5", 150)])
def test_parse_money(text, kop):
    assert calc.parse_money(text) == kop


@pytest.mark.parametrize("text", ["", "abc", "1,234", "-5", "NaN", "Infinity"])
def test_parse_money_rejects(text):
    with pytest.raises(ValueError):
        calc.parse_money(text)


def test_months_back_crosses_year():
    assert calc.months_back("2026-02", 3) == ["2025-12", "2026-01", "2026-02"]
    assert calc.months_back("0001-01", 3) == ["0001-01"]


@pytest.mark.parametrize("max_kop, top, count", [
    (0, 100, 2), (100, 100, 2), (30_000, 30_000, 4), (8_000_000, 8_000_000, 5), (7_096_400, 8_000_000, 5)])
def test_axis_ticks(max_kop, top, count):
    ticks = calc.axis_ticks(max_kop)
    assert ticks[0] == 0 and ticks[-1] == top and len(ticks) == count
