"""Система контроля выполнения плана продаж (учебный MVP, ТЗ №14)."""
import csv
import hmac
import io
import os
import secrets
import sqlite3
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

import click
from flask import (Flask, Response, abort, current_app, flash, g, redirect,
                   render_template, request, session, url_for)
from flask.cli import with_appcontext

import calc

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# shortcut: Москва без перехода на летнее время с 2014 г., фиксированный UTC+3 вместо tzdata; при смене правил — zoneinfo
MSK = timezone(timedelta(hours=3), "Europe/Moscow")


def today_msk():
    return datetime.now(MSK).date()


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.update(
        # shortcut: без SECRET_KEY в окружении ключ случайный, сессии сбрасываются при перезапуске; для постоянной работы задайте его
        SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
        DATABASE=os.environ.get("SALES_DB") or os.path.join(BASE_DIR, "sales.db"),
    )
    if test_config:
        app.config.update(test_config)

    app.jinja_env.filters["money"] = calc.fmt_money
    app.jinja_env.filters["pct"] = calc.fmt_percent
    app.jinja_env.filters["month_ru"] = calc.fmt_month
    app.teardown_appcontext(close_db)
    with app.app_context():
        init_db()

    @app.context_processor
    def inject_csrf():
        if "csrf" not in session:
            session["csrf"] = secrets.token_hex(16)
        return {"csrf_token": session["csrf"]}

    @app.before_request
    def check_csrf():
        if request.method == "POST":
            token = request.form.get("csrf_token", "")
            if not hmac.compare_digest(token, session.get("csrf", "")):
                abort(400, "Форма устарела (CSRF). Обновите страницу и повторите.")

    register_routes(app)
    app.cli.add_command(seed_demo_command)
    return app


# ---------- БД ----------

def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    with open(os.path.join(BASE_DIR, "schema.sql"), encoding="utf-8") as f:
        get_db().executescript(f.read())


def all_managers(active_only=False):
    sql = "SELECT id, name, active FROM managers"
    if active_only:
        sql += " WHERE active = 1"
    return get_db().execute(sql + " ORDER BY name").fetchall()


def manager_by_id(raw):
    try:
        mid = int(raw)
    except (TypeError, ValueError):
        return None
    return get_db().execute("SELECT id, name, active FROM managers WHERE id = ?", (mid,)).fetchone()


def load_report(month, analysis_date):
    start, end = calc.month_bounds(month)
    cutoff = min(analysis_date, end)
    db = get_db()
    managers = db.execute(
        """SELECT id, name, active FROM managers
           WHERE active = 1
              OR id IN (SELECT manager_id FROM plans WHERE month = ?)
              OR id IN (SELECT manager_id FROM sales WHERE sale_date BETWEEN ? AND ?)""",
        (month, start.isoformat(), end.isoformat())).fetchall()
    plans = dict(db.execute("SELECT manager_id, amount_kop FROM plans WHERE month = ?", (month,)).fetchall())
    facts = dict(db.execute(
        """SELECT manager_id, SUM(amount_kop) FROM sales
           WHERE sale_date BETWEEN ? AND ? GROUP BY manager_id""",
        (start.isoformat(), cutoff.isoformat())).fetchall())
    return calc.build_report([tuple(m) for m in managers], plans, facts, month, analysis_date)


def load_dynamics(month, analysis_date, n=6):
    """Сверх ТЗ: выполнение по последним n месяцам (до выбранного), только начавшиеся месяцы с планами или продажами."""
    months, totals, cells = [], {}, {}
    for m in calc.months_back(min(month, analysis_date.isoformat()[:7]), n):
        rows, total, _ = load_report(m, analysis_date)
        if not any(r["plan"] is not None or r["fact"] for r in rows):
            continue
        months.append(m)
        totals[m] = total["percent"]
        for r in rows:
            if r["plan"] is not None or r["fact"]:
                cells.setdefault(r["name"], {})[m] = r
    return {"months": months, "totals": totals, "cells": dict(sorted(cells.items()))}


def calendar_strip(month, analysis_date):
    """Неделя вокруг даты анализа внутри выбранного месяца и даты для стрелок «неделя назад/вперёд»."""
    start, end = calc.month_bounds(month)
    anchor = min(max(analysis_date, start), end)
    first = max(1, min(anchor.day - 3, end.day - 6))
    return {"days": [start.replace(day=first + i) for i in range(7)],
            "back": start.replace(day=max(1, anchor.day - 7)),
            "forward": start.replace(day=min(end.day, anchor.day + 7))}


def report_params():
    """Месяц и дата анализа из запроса; ошибки возвращаются словарём."""
    errors = {}
    raw_date = request.args.get("date", "").strip()
    raw_month = request.args.get("month", "").strip()
    analysis_date = today_msk()
    if raw_date:
        try:
            analysis_date = calc.parse_date(raw_date)
        except ValueError as e:
            errors["date"] = str(e)
    month = analysis_date.isoformat()[:7]
    if raw_month:
        try:
            month = calc.parse_month(raw_month)
        except ValueError as e:
            errors["month"] = str(e)
    return month, analysis_date, errors


# ---------- Маршруты ----------

def register_routes(app):

    @app.get("/")
    def index():
        return redirect(url_for("control"))

    # --- Планы и менеджеры ---

    def render_plans(errors=None, form=None, mgr_errors=None, mgr_form=None, status=200):
        month = request.args.get("month", "").strip()
        sql = """SELECT p.id, p.month, p.manager_id, p.amount_kop, m.name
                 FROM plans p JOIN managers m ON m.id = p.manager_id"""
        params = ()
        if month:
            sql += " WHERE p.month = ?"
            params = (month,)
        plans = get_db().execute(sql + " ORDER BY p.month DESC, m.name", params).fetchall()
        edit_id = request.args.get("edit", type=int)
        if form is None:
            form = {"month": month or today_msk().strftime("%Y-%m")}
            if edit_id:
                p = get_db().execute("SELECT * FROM plans WHERE id = ?", (edit_id,)).fetchone()
                if p:
                    form = {"id": p["id"], "month": p["month"], "manager_id": str(p["manager_id"]),
                            "amount": calc.fmt_money(p["amount_kop"]).replace("\xa0", "")}
        return render_template("plans.html", plans=plans, managers=all_managers(),
                               filter_month=month, form=form, errors=errors or {},
                               mgr_form=mgr_form or {}, mgr_errors=mgr_errors or {}), status

    @app.get("/plans")
    def plans():
        return render_plans()

    @app.post("/managers")
    def add_manager():
        name = request.form.get("name", "").strip()
        err = None
        if not name:
            err = "Укажите имя менеджера."
        elif len(name) > 100:
            err = "Имя не длиннее 100 символов."
        else:
            try:
                with get_db() as db:
                    db.execute("INSERT INTO managers (name) VALUES (?)", (name,))
            except sqlite3.IntegrityError:
                err = "Менеджер с таким именем уже есть."
        if err:
            return render_plans(mgr_errors={"name": err}, mgr_form={"name": name}, status=400)
        flash(f"Менеджер «{name}» добавлен.")
        return redirect(url_for("plans"))

    @app.post("/managers/<int:mid>/toggle")
    def toggle_manager(mid):
        with get_db() as db:
            cur = db.execute("UPDATE managers SET active = 1 - active WHERE id = ?", (mid,))
        if not cur.rowcount:
            abort(404)
        flash("Активность менеджера изменена.")
        return redirect(url_for("plans"))

    @app.post("/plans")
    def save_plan():
        f = request.form
        form = {k: f.get(k, "").strip() for k in ("id", "month", "manager_id", "amount")}
        errors = {}
        existing = None
        if form["id"]:
            existing = get_db().execute("SELECT * FROM plans WHERE id = ?", (form["id"],)).fetchone()
            if not existing:
                abort(404)
        try:
            month = calc.parse_month(form["month"])
        except ValueError as e:
            errors["month"] = str(e)
        mgr = manager_by_id(form["manager_id"])
        if not mgr:
            errors["manager_id"] = "Выберите менеджера."
        elif not mgr["active"] and not (existing and existing["manager_id"] == mgr["id"]):
            errors["manager_id"] = "Менеджер неактивен — план ему не назначается."
        try:
            amount = calc.parse_money(form["amount"])
        except ValueError as e:
            errors["amount"] = str(e)
        if not errors:
            try:
                with get_db() as db:
                    if existing:
                        db.execute("UPDATE plans SET month = ?, manager_id = ?, amount_kop = ? WHERE id = ?",
                                   (month, mgr["id"], amount, existing["id"]))
                    else:
                        db.execute("INSERT INTO plans (month, manager_id, amount_kop) VALUES (?, ?, ?)",
                                   (month, mgr["id"], amount))
            except sqlite3.IntegrityError:
                errors["month"] = "План этому менеджеру на этот месяц уже задан — измените существующий."
        if errors:
            return render_plans(errors=errors, form=form, status=400)
        flash("План сохранён.")
        return redirect(url_for("plans", month=month))

    @app.post("/plans/<int:pid>/delete")
    def delete_plan(pid):
        with get_db() as db:
            db.execute("DELETE FROM plans WHERE id = ?", (pid,))
        flash("План удалён.")
        return redirect(url_for("plans"))

    # --- Продажи ---

    def render_sales(errors=None, form=None, status=200):
        month = request.args.get("month", "").strip()
        filter_error = None
        sql = """SELECT s.id, s.sale_date, s.amount_kop, s.note, m.name
                 FROM sales s JOIN managers m ON m.id = s.manager_id"""
        params = ()
        if month:
            try:
                start, end = calc.month_bounds(calc.parse_month(month))
                sql += " WHERE s.sale_date BETWEEN ? AND ?"
                params = (start.isoformat(), end.isoformat())
            except ValueError as e:
                filter_error = str(e)
        sales = get_db().execute(sql + " ORDER BY s.sale_date DESC, s.id DESC", params).fetchall()
        total = sum(s["amount_kop"] for s in sales)
        return render_template("sales.html", sales=sales, total=total, managers=all_managers(active_only=True),
                               filter_month=month, filter_error=filter_error,
                               form=form or {"sale_date": today_msk().isoformat()},
                               errors=errors or {}), status

    @app.get("/sales")
    def sales():
        return render_sales()

    @app.post("/sales")
    def add_sale():
        f = request.form
        form = {k: f.get(k, "").strip() for k in ("sale_date", "manager_id", "amount", "note")}
        errors = {}
        try:
            sale_date = calc.parse_date(form["sale_date"])
        except ValueError as e:
            errors["sale_date"] = str(e)
        mgr = manager_by_id(form["manager_id"])
        if not mgr:
            errors["manager_id"] = "Выберите менеджера."
        elif not mgr["active"]:
            errors["manager_id"] = "Менеджер неактивен."
        try:
            amount = calc.parse_money(form["amount"])
            if amount == 0:
                errors["amount"] = "Сумма продажи должна быть больше нуля."
        except ValueError as e:
            errors["amount"] = str(e)
        if not form["note"]:
            errors["note"] = "Укажите примечание."
        elif len(form["note"]) > 500:
            errors["note"] = "Примечание не длиннее 500 символов."
        if errors:
            return render_sales(errors=errors, form=form, status=400)
        with get_db() as db:
            db.execute("INSERT INTO sales (sale_date, manager_id, amount_kop, note) VALUES (?, ?, ?, ?)",
                       (sale_date.isoformat(), mgr["id"], amount, form["note"]))
        flash("Продажа добавлена.")
        return redirect(url_for("sales", month=sale_date.strftime("%Y-%m")))

    @app.post("/sales/<int:sid>/delete")
    def delete_sale(sid):
        with get_db() as db:
            db.execute("DELETE FROM sales WHERE id = ?", (sid,))
        flash("Продажа удалена.")
        return redirect(url_for("sales", month=request.form.get("month", "")))

    # --- Контроль выполнения ---

    @app.get("/control")
    def control():
        month, analysis_date, errors = report_params()
        rows, total, excluded = load_report(month, analysis_date)
        start, end = calc.month_bounds(month)
        ticks = calc.axis_ticks(max([r["fact"] for r in rows] + [r["plan"] or 0 for r in rows], default=0))
        nearby = [*calc.months_back(month, 2)]
        if end < date.max:
            nearby.append((end + timedelta(days=1)).isoformat()[:7])
        return render_template("control.html", month=month, analysis_date=analysis_date,
                               cutoff=min(analysis_date, end), future=analysis_date < start,
                               rows=rows, total=total, excluded=excluded, ticks=ticks,
                               nearby=nearby, month_end=end.isoformat(), strip=calendar_strip(month, analysis_date),
                               dynamics=load_dynamics(month, analysis_date),
                               errors=errors), 400 if errors else 200

    @app.get("/control/export.csv")
    def export_csv():
        month, analysis_date, errors = report_params()
        if errors:
            abort(400, "; ".join(errors.values()))
        rows, total, excluded = load_report(month, analysis_date)
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        w.writerow(["Месяц", month, "Дата анализа", analysis_date.isoformat()])
        w.writerow(["Рейтинг", "Менеджер", "Активен", "План, руб.", "Факт, руб.", "Отклонение, руб.",
                    "Выполнение, %", "Прогноз, руб.", "Статус"])
        for r in rows:
            w.writerow([r["rank"] or "", csv_text(r["name"]), "да" if r["active"] else "нет",
                        csv_num(r["plan"], 100), csv_num(r["fact"], 100), csv_num(r["deviation"], 100),
                        csv_num(r["percent"]), csv_num(r["forecast"], 100), row_status(r)])
        w.writerow(["", "Итого (план > 0)", "", csv_num(total["plan"], 100), csv_num(total["fact"], 100),
                    csv_num(total["deviation"], 100), csv_num(total["percent"]),
                    csv_num(total["forecast"], 100), ""])
        if excluded:
            w.writerow(["", "Исключены из общего %:", csv_text(", ".join(r["name"] for r in excluded))])
        name = f"plan_fact_{month}_{analysis_date.isoformat()}.csv"
        return Response("\ufeff" + buf.getvalue(), mimetype="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f"attachment; filename={name}"})

    app.jinja_env.globals["row_status"] = row_status


def row_status(r):
    if r["plan"] is None:
        return "нет плана"
    if r["plan"] == 0:
        return "план 0 — % не определён"
    return ""


def csv_text(s):
    # защита от выполнения формул в Excel/Calc
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


def csv_num(value, divisor=1):
    if value is None:
        return ""
    return str((Decimal(value) / divisor).quantize(Decimal("0.01"), ROUND_HALF_UP)).replace(".", ",")


# ---------- Демо-данные ----------

DEMO_MONTHS = ["2026-10", "2026-11", "2026-12"]
DEMO_MANAGERS = ["Иванова А. (учеб.)", "Петров Б. (учеб.)", "Сидорова В. (учеб.)", "Кузнецов Г. (учеб.)"]
# План в рублях; None — плана нет. У Кузнецова: ноябрь — нулевой план, декабрь — план отсутствует.
DEMO_PLANS = {
    "Иванова А. (учеб.)":  [60_000, 50_000, 45_000],
    "Петров Б. (учеб.)":   [70_000, 60_000, 80_000],
    "Сидорова В. (учеб.)": [50_000, 45_000, 60_000],
    "Кузнецов Г. (учеб.)": [55_000, 0, None],
}


def demo_sales():
    """40 детерминированных учебных продаж: (дата, менеджер, рубли, примечание)."""
    out = []
    for i in range(40):
        month = DEMO_MONTHS[i % 3]
        day = 1 + (i * 7) % (20 if month == "2026-12" else 28)
        rub = 5_000 + (i * 3_137) % 25_000 + (i % 4) * 0.5
        out.append((f"{month}-{day:02d}", DEMO_MANAGERS[i % 4], f"{rub:.2f}",
                    f"Учебная продажа №{i + 1:02d} (вымышленные данные)"))
    return out


@click.command("seed-demo")
@with_appcontext
def seed_demo_command():
    """Загрузить учебные данные. Повторный запуск дублей не создаёт и ничего не удаляет."""
    db = get_db()
    with db:
        db.executemany("INSERT OR IGNORE INTO managers (name) VALUES (?)", [(n,) for n in DEMO_MANAGERS])
        ids = dict(db.execute("SELECT name, id FROM managers").fetchall())
        for name, amounts in DEMO_PLANS.items():
            for month, rub in zip(DEMO_MONTHS, amounts):
                if rub is not None:
                    db.execute("INSERT OR IGNORE INTO plans (month, manager_id, amount_kop) VALUES (?, ?, ?)",
                               (month, ids[name], rub * 100))
        added = 0
        for d, name, rub, note in demo_sales():
            cur = db.execute(
                """INSERT INTO sales (sale_date, manager_id, amount_kop, note)
                   SELECT ?, ?, ?, ? WHERE NOT EXISTS (SELECT 1 FROM sales WHERE note = ?)""",
                (d, ids[name], calc.parse_money(rub), note, note))
            added += cur.rowcount
    click.echo(f"Учебные данные загружены (новых продаж: {added}).")


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=5000)
