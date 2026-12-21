-- Деньги хранятся в целых копейках, даты — ISO YYYY-MM-DD, месяц — YYYY-MM.
CREATE TABLE IF NOT EXISTS managers (
    id      INTEGER PRIMARY KEY,
    name    TEXT    NOT NULL UNIQUE,
    active  INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1))
);

CREATE TABLE IF NOT EXISTS plans (
    id          INTEGER PRIMARY KEY,
    month       TEXT    NOT NULL CHECK (month GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]'),
    manager_id  INTEGER NOT NULL REFERENCES managers(id),
    amount_kop  INTEGER NOT NULL CHECK (amount_kop >= 0),
    UNIQUE (month, manager_id)
);

CREATE TABLE IF NOT EXISTS sales (
    id          INTEGER PRIMARY KEY,
    sale_date   TEXT    NOT NULL CHECK (sale_date GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]-[0-3][0-9]'),
    manager_id  INTEGER NOT NULL REFERENCES managers(id),
    amount_kop  INTEGER NOT NULL CHECK (amount_kop > 0),
    note        TEXT    NOT NULL CHECK (note <> '')
);

CREATE INDEX IF NOT EXISTS sales_date_idx ON sales (sale_date);
