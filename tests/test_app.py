"""Сценарии приёмки ТЗ №14 через HTTP на временной БД."""
import html
import re
import sqlite3

import pytest

from app import create_app


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "test.db")


@pytest.fixture
def client(db_path):
    return make_client(db_path)


def make_client(db_path):
    """Новый экземпляр приложения на том же файле БД — имитация перезапуска."""
    c = create_app({"DATABASE": db_path, "TESTING": True}).test_client()
    c.token = re.search(r'name="csrf_token" value="(\w+)"', c.get("/plans").get_data(as_text=True)).group(1)
    return c


def post(c, url, **data):
    return c.post(url, data={"csrf_token": c.token, **data})


def add_manager(c, name):
    assert post(c, "/managers", name=name).status_code == 302
    return sqlite3.connect(c.application.config["DATABASE"]).execute(
        "SELECT id FROM managers WHERE name = ?", (name,)).fetchone()[0]


def control_text(c, month, date):
    page = c.get(f"/control?month={month}&date={date}").get_data(as_text=True)
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page))).replace("\xa0", " ")


def counts(db_path):
    con = sqlite3.connect(db_path)
    return [con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("managers", "plans", "sales")]


def test_plan_100k_fact_80k(client):
    mid = add_manager(client, "Анна")
    post(client, "/plans", month="2026-04", manager_id=mid, amount="100000")
    post(client, "/sales", sale_date="2026-04-05", manager_id=mid, amount="50000", note="Заказ 1")
    post(client, "/sales", sale_date="2026-04-20", manager_id=mid, amount="30000", note="Заказ 2")
    text = control_text(client, "2026-04", "2026-04-30")
    assert "Анна 100 000,00 80 000,00 -20 000,00 80,00 %" in text


def test_forecast_on_april_10(client):
    mid = add_manager(client, "Анна")
    post(client, "/plans", month="2026-04", manager_id=mid, amount="100000")
    post(client, "/sales", sale_date="2026-04-10", manager_id=mid, amount="30000", note="Заказ")
    post(client, "/sales", sale_date="2026-04-11", manager_id=mid, amount="99999", note="После даты анализа")
    text = control_text(client, "2026-04", "2026-04-10")
    assert "30 000,00" in text and "90 000,00" in text and "99 999" not in text
    # будущий месяц — прогноза нет, завершённый — прогноз = факт
    assert "Месяц ещё не начался" in control_text(client, "2026-04", "2026-03-31")
    csv = client.get("/control/export.csv?month=2026-04&date=2026-05-15").get_data(as_text=True)
    assert "129999,00;29999,00;130,00;129999,00" in csv


def test_no_plan_and_zero_plan_do_not_distort_total(client):
    a, b, z = (add_manager(client, n) for n in ("Анна", "Борис", "Зоя"))
    post(client, "/plans", month="2026-04", manager_id=a, amount="100000")
    post(client, "/plans", month="2026-04", manager_id=z, amount="0")
    for mid, amount in ((a, "50000"), (b, "500000"), (z, "70000")):
        post(client, "/sales", sale_date="2026-04-05", manager_id=mid, amount=amount, note="Заказ")
    text = control_text(client, "2026-04", "2026-04-30")
    assert "Итого (менеджеры с планом > 0) 100 000,00 50 000,00 -50 000,00 50,00 %" in text
    assert "Борис (нет плана)" in text and "Зоя (план 0 — % не определён)" in text


def test_data_survives_restart(db_path):
    c = make_client(db_path)
    mid = add_manager(c, "Анна")
    post(c, "/plans", month="2026-04", manager_id=mid, amount="100000")
    post(c, "/sales", sale_date="2026-04-05", manager_id=mid, amount="80000", note="Заказ")
    restarted = make_client(db_path)
    assert "Анна 100 000,00 80 000,00 -20 000,00 80,00 %" in control_text(restarted, "2026-04", "2026-04-30")


def test_bad_input_gives_message_and_keeps_data(client, db_path):
    mid = add_manager(client, "Анна")
    post(client, "/plans", month="2026-04", manager_id=mid, amount="100000")
    before = counts(db_path)
    cases = [
        ("/sales", dict(sale_date="2026-02-30", manager_id=mid, amount="1", note="x"), "Дата в формате"),
        ("/sales", dict(sale_date="2026-04-01", manager_id=mid, amount="abc", note="x"), "Сумма должна быть числом"),
        ("/sales", dict(sale_date="2026-04-01", manager_id=mid, amount="0", note="x"), "больше нуля"),
        ("/sales", dict(sale_date="2026-04-01", manager_id="999", amount="1", note="x"), "Выберите менеджера"),
        ("/sales", dict(sale_date="2026-04-01", manager_id=mid, amount="1", note=""), "Укажите примечание"),
        ("/plans", dict(month="2026-13", manager_id=mid, amount="1"), "ГГГГ-ММ"),
        ("/plans", dict(month="2026-04", manager_id=mid, amount="1,234"), "двух знаков"),
        ("/plans", dict(month="2026-04", manager_id=mid, amount="5"), "уже задан"),
        ("/managers", dict(name="Анна"), "уже есть"),
    ]
    for url, data, message in cases:
        r = post(client, url, **data)
        assert r.status_code == 400 and message in r.get_data(as_text=True), (url, data)
    assert counts(db_path) == before
    assert "100\xa0000,00" in client.get("/plans").get_data(as_text=True)


def test_plan_edit_conflict_keeps_both_plans(client, db_path):
    mid = add_manager(client, "Анна")
    post(client, "/plans", month="2026-04", manager_id=mid, amount="100")
    post(client, "/plans", month="2026-05", manager_id=mid, amount="200")
    r = post(client, "/plans", id="2", month="2026-04", manager_id=mid, amount="300")
    assert r.status_code == 400
    rows = sqlite3.connect(db_path).execute("SELECT month, amount_kop FROM plans ORDER BY month").fetchall()
    assert rows == [("2026-04", 10000), ("2026-05", 20000)]


def test_inactive_manager_rejected_by_server(client):
    mid = add_manager(client, "Анна")
    post(client, f"/managers/{mid}/toggle")
    r = post(client, "/sales", sale_date="2026-04-01", manager_id=mid, amount="1", note="x")
    assert r.status_code == 400 and "неактивен" in r.get_data(as_text=True)


def test_post_without_csrf_rejected(client, db_path):
    assert client.post("/managers", data={"name": "Анна"}).status_code == 400
    assert counts(db_path) == [0, 0, 0]


def test_html_escaped_and_csv_formula_guarded(client):
    mid = add_manager(client, "=1+1<b>")
    post(client, "/plans", month="2026-04", manager_id=mid, amount="100")
    assert "&lt;b&gt;" in client.get("/plans").get_data(as_text=True)
    csv = client.get("/control/export.csv?month=2026-04&date=2026-04-30").get_data(as_text=True)
    assert "'=1+1<b>" in csv


def test_sales_month_filter(client):
    mid = add_manager(client, "Анна")
    post(client, "/sales", sale_date="2026-04-30", manager_id=mid, amount="1", note="апрельская")
    post(client, "/sales", sale_date="2026-05-01", manager_id=mid, amount="1", note="майская")
    page = client.get("/sales?month=2026-04").get_data(as_text=True)
    assert "апрельская" in page and "майская" not in page


def test_seed_demo_idempotent(client, db_path):
    runner = client.application.test_cli_runner()
    assert runner.invoke(args=["seed-demo"]).exit_code == 0
    assert counts(db_path) == [4, 11, 40]
    runner.invoke(args=["seed-demo"])
    assert counts(db_path) == [4, 11, 40]
    text = control_text(client, "2026-12", "2026-12-21")
    assert "Кузнецов Г. (учеб.) (нет плана)" in text
    assert "план 0" in control_text(client, "2026-11", "2026-12-21")


def test_delete_forms_carry_csrf_and_work(client, db_path):
    mid = add_manager(client, "Анна")
    post(client, "/plans", month="2026-04", manager_id=mid, amount="100")
    post(client, "/sales", sale_date="2026-04-01", manager_id=mid, amount="1", note="x")
    for page, url in (("/sales", "/sales/1/delete"), ("/plans", "/plans/1/delete")):
        form = re.search(rf'action="{url}".*?name="csrf_token" value="(\w*)"', client.get(page).get_data(as_text=True), re.S)
        assert client.post(url, data={"csrf_token": form.group(1)}).status_code == 302
    assert counts(db_path) == [1, 0, 0]


def test_chart_and_dynamics_from_db(client):
    mid = add_manager(client, "Анна")
    post(client, "/plans", month="2026-03", manager_id=mid, amount="100")
    post(client, "/plans", month="2026-04", manager_id=mid, amount="200")
    post(client, "/sales", sale_date="2026-03-02", manager_id=mid, amount="50", note="x")
    post(client, "/sales", sale_date="2026-04-02", manager_id=mid, amount="300", note="x")
    page = client.get("/control?month=2026-04&date=2026-04-30").get_data(as_text=True)
    assert 'class="bar plan" style="height: 66.67%"' in page and 'class="bar fact" style="height: 100.0%"' in page
    dyn = control_text(client, "2026-04", "2026-04-30").split("Динамика выполнения")[1]
    assert "2026-03 2026-04" in dyn and "2026-02" not in dyn
    assert "Анна 50,00 % 150,00 %" in dyn
    assert page.count("Динамика выполнения") == 1 and "<title>Контроль выполнения —" in page


def test_dynamics_missing_zero_and_future_plans(client):
    a, b, z = (add_manager(client, n) for n in ("Анна", "Борис", "Зоя"))
    for month in ("2026-04", "2026-05"):
        post(client, "/plans", month=month, manager_id=a, amount="100")
    post(client, "/plans", month="2026-04", manager_id=z, amount="0")
    for mid in (a, b, z):
        post(client, "/sales", sale_date="2026-04-02", manager_id=mid, amount="50", note="x")
    page = client.get("/control?month=2026-04&date=2026-04-30").get_data(as_text=True)
    assert page.count('class="bar plan"') == 2 and page.count('class="bar fact"') == 3  # у Бориса плана нет
    dyn = control_text(client, "2026-05", "2026-04-30").split("Динамика выполнения")[1]
    assert "2026-05" not in dyn  # месяц ещё не начался
    assert "Анна 50,00 % Борис нет плана Зоя план 0 — % не определён Итого (план > 0) 50,00 %" in dyn


def test_calendar_strip_and_month_links(client):
    add_manager(client, "Анна")
    page = html.unescape(client.get("/control?month=2026-02&date=2026-02-27").get_data(as_text=True))
    days = re.findall(r'class="day[^"]*" href="/control\?month=2026-02&date=([\d-]+)"', page)
    assert days == [f"2026-02-{d}" for d in range(22, 29)]
    assert re.search(r'class="day current" href="[^"]*date=2026-02-27"', page)
    assert "month=2026-01&date=2026-02-27" in page and "month=2026-03&date=2026-02-27" in page
    # дата анализа вне месяца: в полоске ничего не выбрано
    assert "day current" not in client.get("/control?month=2026-02&date=2026-04-01").get_data(as_text=True)


@pytest.mark.parametrize("month", ["0001-01", "9999-12"])
def test_control_at_calendar_limits(client, month):
    add_manager(client, "Анна")
    assert client.get(f"/control?month={month}&date={month}-15").status_code == 200
