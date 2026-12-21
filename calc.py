"""Чистые расчёты и разбор ввода. Деньги — целые копейки, коэффициенты — Decimal."""
import calendar
import itertools
import re
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

MONTHS_RU = ("Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль",
             "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь")
MAX_KOP = 99_999_999_999_999  # 999 999 999 999,99 ₽


def parse_money(text):
    """'100 000,50' -> 10000050 копеек. ValueError с русским текстом при ошибке."""
    s = (text or "").strip().replace(" ", "").replace("\xa0", "").replace(",", ".")
    if not s:
        raise ValueError("Укажите сумму.")
    try:
        d = Decimal(s)
    except InvalidOperation:
        raise ValueError("Сумма должна быть числом, например 15000,50.")
    if not d.is_finite():
        raise ValueError("Сумма должна быть числом, например 15000,50.")
    if d != d.quantize(Decimal("0.01")):
        raise ValueError("Не больше двух знаков после запятой (копейки).")
    kop = int(d * 100)
    if kop < 0:
        raise ValueError("Сумма не может быть отрицательной.")
    if kop > MAX_KOP:
        raise ValueError("Слишком большая сумма.")
    return kop


def parse_month(text):
    s = (text or "").strip()
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", s):
        raise ValueError("Месяц в формате ГГГГ-ММ.")
    return s


def parse_date(text):
    s = (text or "").strip()
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            raise ValueError
        return date.fromisoformat(s)
    except ValueError:
        raise ValueError("Дата в формате ГГГГ-ММ-ДД.")


def month_bounds(month):
    y, m = map(int, month.split("-"))
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def months_back(month, n):
    """n месяцев по month включительно, по возрастанию: months_back('2026-02', 3) -> ['2025-12', '2026-01', '2026-02']."""
    y, m = map(int, month.split("-"))
    out = []
    for _ in range(n):
        if y < 1:  # date не поддерживает год 0
            break
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return out[::-1]


def fmt_month(month):
    """'2026-12' -> 'Декабрь 2026'."""
    y, m = month.split("-")
    return f"{MONTHS_RU[int(m) - 1]} {y}"


def axis_ticks(max_kop):
    """Круглые деления шкалы графика от 0 до значения не меньше max_kop (шаг 1/2/5·10^k рублей, до 5 интервалов)."""
    step = 100
    for mult in itertools.cycle((2, 2.5, 2)):
        if step * 5 >= max_kop:
            break
        step = int(step * mult)
    return [step * i for i in range(max(1, -(-max_kop // step)) + 1)]


def percent(fact_kop, plan_kop):
    """Процент выполнения; None, если плана нет или он 0 (не определён)."""
    if not plan_kop:
        return None
    return Decimal(fact_kop) * 100 / Decimal(plan_kop)


def forecast(fact_kop, month, analysis_date):
    """Прогноз итога месяца по среднему дневному темпу, Decimal копеек; None для будущего месяца."""
    start, end = month_bounds(month)
    if analysis_date < start:
        return None
    if analysis_date >= end:
        return Decimal(fact_kop)
    return Decimal(fact_kop) / analysis_date.day * end.day


def build_report(managers, plans, facts, month, analysis_date):
    """managers: [(id, name, active)]; plans/facts: {manager_id: копейки}.

    Возвращает строки, итог по менеджерам с планом > 0 и список исключённых.
    """
    rows = []
    for mid, name, active in managers:
        plan = plans.get(mid)  # None = плана нет, 0 = нулевой план
        fact = facts.get(mid, 0)
        rows.append({
            "manager_id": mid, "name": name, "active": active,
            "plan": plan, "fact": fact,
            "deviation": None if plan is None else fact - plan,
            "percent": percent(fact, plan),
            "forecast": forecast(fact, month, analysis_date),
            "rank": None,
        })
    ranked = sorted((r for r in rows if r["percent"] is not None),
                    key=lambda r: (-r["percent"], -r["fact"], r["name"]))
    for i, r in enumerate(ranked, 1):
        r["rank"] = i
    rows.sort(key=lambda r: (r["rank"] is None, r["rank"] or 0, r["name"]))

    included = [r for r in rows if r["percent"] is not None]
    plan_sum = sum(r["plan"] for r in included)
    fact_sum = sum(r["fact"] for r in included)
    fc = [r["forecast"] for r in included]
    total = {
        "plan": plan_sum, "fact": fact_sum, "deviation": fact_sum - plan_sum,
        "percent": percent(fact_sum, plan_sum),
        "forecast": None if not included or fc[0] is None else sum(fc),
    }
    excluded = [r for r in rows if r["percent"] is None]
    return rows, total, excluded


def fmt_money(kop):
    """Копейки (int или Decimal) -> '100 000,00'."""
    if kop is None:
        return "—"
    rub = (Decimal(kop) / 100).quantize(Decimal("0.01"), ROUND_HALF_UP)
    return f"{rub:,.2f}".replace(",", "\xa0").replace(".", ",")


def fmt_percent(p):
    if p is None:
        return "—"
    return f"{p.quantize(Decimal('0.01'), ROUND_HALF_UP):.2f}".replace(".", ",") + "\xa0%"
