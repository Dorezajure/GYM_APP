"""
Дневник тренировок — бэкенд (FastAPI + PostgreSQL).

Структура проекта:
    main.py          ← этот файл: только API и раздача index.html
    index.html       ← фронтенд (вся вёрстка, стили, JS)
    requirements.txt
    fitness.db       ← создаётся автоматически

Запуск:
    uvicorn main:app --reload
"""
import os
import re
from datetime import datetime
from typing import Optional

import psycopg
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

# ---------------------------------------------------------------- Пути и константы
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE_URL = os.environ.get("DATABASE_URL")
INDEX_HTML_PATH = os.path.join(BASE_DIR, "index.html")
STATIC_DIR = os.path.join(BASE_DIR, "static")

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIME_RE = re.compile(r"^\d{2}:\d{2}$")

VALID_WORKOUT_TYPES = {"back_triceps", "chest_shoulders_biceps", "legs_cardio"}
VALID_DIFFICULTIES = {"easy", "medium", "hard"}

app = FastAPI(
    title="Fitness Diary API",
    description="Backend для дневника тренировок. Фронтенд — статический index.html.",
)


# ---------------------------------------------------------------- Статика (фото/гифки достижений)
if os.path.isdir(STATIC_DIR):
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


# ---------------------------------------------------------------- БД
def get_db() -> psycopg.Connection:
    if not DATABASE_URL:
        raise RuntimeError(
            "Переменная окружения DATABASE_URL не задана. "
            "Локально: export DATABASE_URL=postgres://...</путь>"
        )
    conn = psycopg.connect(DATABASE_URL)
    conn.row_factory = psycopg.rows.dict_row
    return conn


def ensure_column(conn: psycopg.Connection, table: str, column: str, ddl: str) -> None:
    cols = [
        r["column_name"]
        for r in conn.execute(
            """
            SELECT column_name FROM information_schema.columns
            WHERE table_name = %s
            """,
            (table,),
        ).fetchall()
    ]
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def init_db() -> None:
    conn = get_db()
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS exercises (
                id          SERIAL PRIMARY KEY,
                date        TEXT    NOT NULL,
                name        TEXT    NOT NULL,
                name_key    TEXT    NOT NULL,
                sets        INTEGER,
                reps        INTEGER,
                reps_detail TEXT,
                weight      DOUBLE PRECISION,
                created_at  TEXT    NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_name_date ON exercises(name_key, date, id)"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_date ON exercises(date)")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS workout_days (
                date          TEXT PRIMARY KEY,
                comment       TEXT,
                started_at    TEXT,
                finished_at   TEXT,
                body_weight   DOUBLE PRECISION,
                workout_type  TEXT,
                difficulty    TEXT
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS cardio_sessions (
                id            SERIAL PRIMARY KEY,
                date          TEXT NOT NULL,
                device        TEXT NOT NULL,
                duration_min  INTEGER,
                speed         DOUBLE PRECISION,
                inclination   DOUBLE PRECISION,
                load_level    DOUBLE PRECISION,
                created_at    TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_cardio_date ON cardio_sessions(date)"
        )
        ensure_column(conn, "exercises",    "reps_detail",  "TEXT")
        ensure_column(conn, "workout_days", "body_weight",  "DOUBLE PRECISION")
        ensure_column(conn, "workout_days", "workout_type", "TEXT")
        ensure_column(conn, "workout_days", "difficulty",   "TEXT")
        conn.commit()
    finally:
        conn.close()


init_db()


# ---------------------------------------------------------------- Хелперы
def norm(name: str) -> str:
    return " ".join(name.strip().lower().split())


def check_date(value: str) -> str:
    if not DATE_RE.match(value or ""):
        raise HTTPException(400, "Дата должна быть в формате YYYY-MM-DD")
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(400, "Некорректная дата")
    return value


def check_time(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    if not TIME_RE.match(value):
        raise HTTPException(400, "Время должно быть в формате HH:MM")
    h, m = int(value[:2]), int(value[3:])
    if not (0 <= h < 24 and 0 <= m < 60):
        raise HTTPException(400, "Некорректное время")
    return value


def parse_reps_input(reps_detail: Optional[str], fallback_reps: Optional[int]):
    if not reps_detail or not str(reps_detail).strip():
        if fallback_reps is None:
            return None, None, None
        return int(fallback_reps), None, 1

    parts = [p for p in re.split(r"[,;\s]+", str(reps_detail).strip()) if p]
    if not parts:
        if fallback_reps is None:
            return None, None, None
        return int(fallback_reps), None, 1

    nums = []
    for p in parts:
        try:
            v = int(p)
        except (ValueError, TypeError):
            raise HTTPException(400, f"Некорректное число повторений: «{p}»")
        if v < 0 or v > 999:
            raise HTTPException(400, f"Повторения должны быть 0–999: «{p}»")
        nums.append(v)

    if len(nums) == 1:
        return nums[0], None, 1

    avg = int(sum(nums) / len(nums) + 0.5)
    return avg, ",".join(str(n) for n in nums), len(nums)


def prev_for(conn: psycopg.Connection, row: dict):
    return conn.execute(
        """
        SELECT * FROM exercises
        WHERE name_key = %s
          AND (date < %s OR (date = %s AND id < %s))
        ORDER BY date DESC, id DESC
        LIMIT 1
        """,
        (row["name_key"], row["date"], row["date"], row["id"]),
    ).fetchone()


def make_item(row: dict, prev: Optional[dict]) -> dict:
    reps_delta: Optional[int] = None
    weight_delta: Optional[float] = None

    if prev is not None:
        if prev["reps"] is not None and row["reps"] is not None:
            reps_delta = row["reps"] - prev["reps"]
        if prev["weight"] is not None and row["weight"] is not None:
            weight_delta = round(row["weight"] - prev["weight"], 2)

    return {
        "id": row["id"],
        "name": row["name"],
        "sets": row["sets"],
        "reps": row["reps"],
        "reps_detail": row["reps_detail"] if "reps_detail" in row.keys() else None,
        "weight": row["weight"],
        "improved": {
            "reps": reps_delta is not None and reps_delta > 0,
            "weight": weight_delta is not None and weight_delta > 0,
        },
        "reps_delta": reps_delta,
        "weight_delta": weight_delta,
        "prev": None if prev is None else {
            "date": prev["date"], "sets": prev["sets"],
            "reps": prev["reps"], "weight": prev["weight"],
        },
    }


# ---------------------------------------------------------------- Модели
class ExerciseIn(BaseModel):
    date: str
    name: str
    sets: Optional[int] = None
    reps: Optional[int] = None
    reps_detail: Optional[str] = None
    weight: Optional[float] = None


class DayNotesIn(BaseModel):
    date: str
    comment: Optional[str] = None
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    body_weight: Optional[float] = None
    workout_type: Optional[str] = None
    difficulty: Optional[str] = None


class CardioIn(BaseModel):
    date: str
    device: str
    duration_min: Optional[int] = None
    speed: Optional[float] = None
    inclination: Optional[float] = None
    load_level: Optional[float] = None


# ---------------------------------------------------------------- API: дни
@app.get("/api/day")
def get_day(date: str):
    check_date(date)
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT * FROM exercises WHERE date = %s ORDER BY id", (date,)
        ).fetchall()
        items = [make_item(r, prev_for(conn, r)) for r in rows]
        nd = conn.execute(
            "SELECT * FROM workout_days WHERE date = %s", (date,)
        ).fetchone()
        notes = {
            "comment": nd["comment"] if nd else None,
            "started_at": nd["started_at"] if nd else None,
            "finished_at": nd["finished_at"] if nd else None,
            "body_weight": nd["body_weight"] if nd else None,
            "workout_type": nd["workout_type"] if nd else None,
            "difficulty": nd["difficulty"] if nd else None,
        }
        cardio = conn.execute(
            "SELECT * FROM cardio_sessions WHERE date = %s ORDER BY id", (date,)
        ).fetchall()
    finally:
        conn.close()
    return {"date": date, "items": items, "notes": notes, "cardio": cardio}


@app.get("/api/template")
def get_template(workout_type: str, include_done: bool = False):
    """Порядок упражнений последней тренировки с выбранной группой мышц (workout_type).

    Используется для подсказки «следующее упражнение»: фронтенд запрашивает шаблон
    и вычёркивает уже добавленные в текущий день названия.
    """
    if workout_type not in VALID_WORKOUT_TYPES:
        return {"workout_type": workout_type, "items": []}
    conn = get_db()
    try:
        # Самый свежий день с этой группой мышц, у которого есть упражнения
        day = conn.execute(
            """
            SELECT wd.date
            FROM workout_days wd
            WHERE wd.workout_type = %s
              AND EXISTS (SELECT 1 FROM exercises e WHERE e.date = wd.date)
            ORDER BY wd.date DESC
            LIMIT 1
            """,
            (workout_type,),
        ).fetchone()
        if not day:
            return {"workout_type": workout_type, "items": []}
        rows = conn.execute(
            "SELECT name FROM exercises WHERE date = %s ORDER BY id", (day["date"],)
        ).fetchall()
        # Сохраняем уникальную последовательность, но с учетом повторов:
        # если упражнение встречалось в шаблоне несколько раз, оно должно
        # предлагаться столько же раз, сколько в последний раз.
        items = [r["name"] for r in rows]
    finally:
        conn.close()
    return {"workout_type": workout_type, "items": items}


@app.get("/api/month")
def get_month(year: int, month: int):
    if not 1 <= month <= 12:
        raise HTTPException(400, "Месяц должен быть от 1 до 12")
    prefix = f"{year:04d}-{month:02d}"
    conn = get_db()
    try:
        rows = conn.execute(
            """
            SELECT date FROM exercises    WHERE substr(date, 1, 7) = %s
            UNION
            SELECT date FROM workout_days WHERE substr(date, 1, 7) = %s
            ORDER BY date
            """,
            (prefix, prefix),
        ).fetchall()
    finally:
        conn.close()
    return {"dates": [r["date"] for r in rows]}


@app.get("/api/weights")
def get_weights(year: int, month: int):
    if not 1 <= month <= 12:
        raise HTTPException(400, "Месяц должен быть от 1 до 12")
    prefix = f"{year:04d}-{month:02d}"
    conn = get_db()
    try:
        rows = conn.execute(
            """
            SELECT date, body_weight FROM workout_days
            WHERE substr(date, 1, 7) = %s AND body_weight IS NOT NULL
            ORDER BY date
            """,
            (prefix,),
        ).fetchall()
    finally:
        conn.close()
    return {"items": [{"date": r["date"], "weight": r["body_weight"]} for r in rows]}


@app.put("/api/day/notes")
def save_day_notes(payload: DayNotesIn):
    check_date(payload.date)
    started_at = check_time(payload.started_at)
    finished_at = check_time(payload.finished_at)
    comment = (payload.comment or "").strip() or None

    workout_type = (payload.workout_type or "").strip() or None
    difficulty   = (payload.difficulty or "").strip() or None

    if workout_type is not None and workout_type not in VALID_WORKOUT_TYPES:
        raise HTTPException(400, "Некорректный тип тренировки")
    if difficulty is not None and difficulty not in VALID_DIFFICULTIES:
        raise HTTPException(400, "Некорректная сложность")

    body_weight = payload.body_weight
    if body_weight is not None and not (0 < body_weight < 500):
        raise HTTPException(400, "Вес тела должен быть больше 0 и меньше 500 кг")

    conn = get_db()
    try:
        if (not comment and not started_at and not finished_at
                and body_weight is None and workout_type is None and difficulty is None):
            conn.execute("DELETE FROM workout_days WHERE date = %s", (payload.date,))
        else:
            conn.execute(
                """
                INSERT INTO workout_days
                    (date, comment, started_at, finished_at, body_weight, workout_type, difficulty)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT(date) DO UPDATE SET
                    comment      = excluded.comment,
                    started_at   = excluded.started_at,
                    finished_at  = excluded.finished_at,
                    body_weight  = excluded.body_weight,
                    workout_type = excluded.workout_type,
                    difficulty   = excluded.difficulty
                """,
                (payload.date, comment, started_at, finished_at, body_weight,
                 workout_type, difficulty),
            )
        conn.commit()
    finally:
        conn.close()
    return {"ok": True}


# ---------------------------------------------------------------- API: кардио
@app.post("/api/cardio")
def add_cardio(payload: CardioIn):
    check_date(payload.date)
    device = (payload.device or "").strip()
    if device not in {"treadmill", "elliptical"}:
        raise HTTPException(400, "Некорректный кардио-тренажёр")
    if payload.duration_min is not None and not (0 < payload.duration_min <= 600):
        raise HTTPException(400, "Длительность должна быть 1–600 мин")
    if payload.speed is not None and not (0 < payload.speed < 60):
        raise HTTPException(400, "Скорость должна быть больше 0 и меньше 60")
    if payload.inclination is not None and not (0 <= payload.inclination <= 40):
        raise HTTPException(400, "Наклон должен быть 0–40")
    if payload.load_level is not None and not (0 <= payload.load_level <= 99):
        raise HTTPException(400, "Нагрузка должна быть 0–99")

    conn = get_db()
    try:
        cur = conn.execute(
            """
            INSERT INTO cardio_sessions
                (date, device, duration_min, speed, inclination, load_level, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (payload.date, device, payload.duration_min, payload.speed,
             payload.inclination, payload.load_level,
             datetime.now().isoformat(timespec="seconds")),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM cardio_sessions WHERE id = %s",
            (cur.fetchone()["id"],),
        ).fetchone()
    finally:
        conn.close()
    return row


@app.delete("/api/cardio/{item_id}")
def delete_cardio(item_id: int):
    conn = get_db()
    try:
        cur = conn.execute(
            "DELETE FROM cardio_sessions WHERE id = %s", (item_id,)
        )
        conn.commit()
    finally:
        conn.close()
    if cur.rowcount == 0:
        raise HTTPException(404, "Запись не найдена")
    return {"ok": True}


# ---------------------------------------------------------------- API: упражнения
@app.post("/api/exercises")
def add_exercise(payload: ExerciseIn):
    check_date(payload.date)
    name = payload.name.strip()
    if not name:
        raise HTTPException(400, "Укажите название упражнения")

    avg_reps, detail, count = parse_reps_input(payload.reps_detail, payload.reps)

    sets = payload.sets
    if sets is None and count is not None and count > 1:
        sets = count

    conn = get_db()
    try:
        cur = conn.execute(
            """
            INSERT INTO exercises
               (date, name, name_key, sets, reps, reps_detail, weight, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id""",
            (payload.date, name, norm(name), sets, avg_reps, detail, payload.weight,
             datetime.now().isoformat(timespec="seconds")),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM exercises WHERE id = %s",
                           (cur.fetchone()["id"],)).fetchone()
        return make_item(row, prev_for(conn, row))
    finally:
        conn.close()


@app.delete("/api/exercises/{item_id}")
def delete_exercise(item_id: int):
    conn = get_db()
    try:
        cur = conn.execute("DELETE FROM exercises WHERE id = %s", (item_id,))
        conn.commit()
    finally:
        conn.close()
    if cur.rowcount == 0:
        raise HTTPException(404, "Запись не найдена")
    return {"ok": True}


@app.get("/api/summary")
def get_summary():
    conn = get_db()
    try:
        keys = conn.execute("SELECT name_key FROM exercises GROUP BY name_key").fetchall()
        items = []
        for k in keys:
            last = conn.execute(
                "SELECT * FROM exercises WHERE name_key = %s ORDER BY date DESC, id DESC LIMIT 1",
                (k["name_key"],),
            ).fetchone()
            items.append({
                "name_key": k["name_key"],
                "name": last["name"],
                "date": last["date"],
                "sets": last["sets"],
                "reps": last["reps"],
                "reps_detail": last["reps_detail"] if "reps_detail" in last.keys() else None,
                "weight": last["weight"],
            })
    finally:
        conn.close()
    items.sort(key=lambda x: x["date"], reverse=True)
    return {"items": items}


# ---------------------------------------------------------------- Раздача фронтенда
# ---------------------------------------------------------------- API: аналитика
@app.get("/api/analytics")
def get_analytics(year: int, month: int):
    """Прогресс по упражнениям за месяц: для каждого name_key — точки {date, weight}
    и сводка (первое и последнее значение веса за месяц, дельта)."""
    if not 1 <= month <= 12:
        raise HTTPException(400, "Месяц должен быть от 1 до 12")
    prefix = f"{year:04d}-{month:02d}"
    conn = get_db()
    try:
        rows = conn.execute(
            """
            SELECT date, name_key, name, weight
            FROM exercises
            WHERE substr(date, 1, 7) = %s AND weight IS NOT NULL
            ORDER BY name_key, date, id
            """,
            (prefix,),
        ).fetchall()
    finally:
        conn.close()

    by_key = {}
    order = []
    for r in rows:
        key = r["name_key"]
        if key not in by_key:
            by_key[key] = {"name_key": key, "name": r["name"], "points": []}
            order.append(key)
        by_key[key]["points"].append({"date": r["date"], "weight": r["weight"]})

    items = []
    for key in order:
        pts = by_key[key]["points"]
        first = pts[0]["weight"]
        last = pts[-1]["weight"]
        items.append({
            "name_key": key,
            "name": by_key[key]["name"],
            "points": pts,
            "first_weight": first,
            "last_weight": last,
            "delta": round(last - first, 2),
        })
    return {"items": items}


# ---------------------------------------------------------------- API: тепловая карта
@app.get("/api/heatmap")
def get_heatmap(year: int, month: int):
    """Тепловая карта активности за последние 26 недель, заканчивая выбранным месяцем.
    По каждой дате: sessions (число тренировок), sets (сумма подходов),
    volume (объём в кг = sets*reps*weight)."""
    if not 1 <= month <= 12:
        raise HTTPException(400, "Месяц должен быть от 1 до 12")

    from datetime import timedelta

    # Последний день выбранного месяца — правая граница диапазона
    end = datetime(year, month, 1)
    if month == 12:
        next_month = datetime(year + 1, 1, 1)
    else:
        next_month = datetime(year, month + 1, 1)
    end_day = next_month - timedelta(days=1)          # последний день месяца
    end = end_day

    # 26 недель назад + 6 дней = стартовая дата
    start = end - timedelta(days=26 * 7 - 1)
    start_day = start.day
    start_month = start.month
    start_year = start.year
    n_days = (end - start).days + 1                    # должно быть 26*7 = 182

    start_fmt = start.strftime("%Y-%m-%d")
    end_fmt = end.strftime("%Y-%m-%d")

    conn = get_db()
    daily = {}
    try:
        # Заготовка: все дни диапазона с нулями
        for i in range(n_days):
            d = (start + timedelta(days=i)).strftime("%Y-%m-%d")
            daily[d] = {"sessions": 0, "sets": 0, "volume": 0.0}

        rows = conn.execute(
            """
            SELECT date,
                   COALESCE(SUM(sets), 0) AS sets,
                   COALESCE(SUM(COALESCE(sets,0)*COALESCE(reps,0)*COALESCE(weight,0)), 0) AS volume
            FROM exercises
            WHERE date >= %s AND date <= %s AND sets IS NOT NULL
            GROUP BY date
            """,
            (start_fmt, end_fmt),
        ).fetchall()

        for r in rows:
            d = r["date"]
            if d in daily:
                daily[d]["sets"] += int(r["sets"])
                daily[d]["volume"] += round(float(r["volume"]), 1)

        # sessions = число записей активности в день (упражнения + кардио) — даёт градацию интенсивности
        act = conn.execute(
            """
            SELECT date, COUNT(*) AS c FROM (
                SELECT date FROM exercises    WHERE date >= %s AND date <= %s
                UNION ALL
                SELECT date FROM cardio_sessions WHERE date >= %s AND date <= %s
            ) t GROUP BY date
            """,
            (start_fmt, end_fmt, start_fmt, end_fmt),
        ).fetchall()
        for r in act:
            if r["date"] in daily:
                daily[r["date"]]["sessions"] = int(r["c"])
    finally:
        conn.close()

    days = [{"date": d, **daily[d]} for d in daily]
    days.sort(key=lambda x: x["date"])

    # Показатели первой недели для выборки (для контекста, не используются фронтом критически)
    return {
        "start_date": start_fmt,
        "end_date": end_fmt,
        "start_day": start_day,
        "start_month": start_month,
        "start_year": start_year,
        "weeks": "26",
        "days": days,
    }


# ---------------------------------------------------------------- API: достижения
# Правила достижений. goal — порог метрики, metric — что считаем:
#   "streak"   текущая серия дней подряд с активностью
#   "total"    всего дней с активностью
#   "sets"     всего подходов
#   "volume_kg" всего объёма в кг (sets*reps*weight)
# image — больше не используется: стикер-бейдж с эмодзи формируется на фронтенде (image = None).
ACHIEVEMENTS = [
    {"key": "first_workout", "title": "Первая тренировка", "desc": "Записан первый день активности", "icon": "🔥", "metric": "total", "goal": 1, "image": None},
    {"key": "total_10",      "title": "Десятка",          "desc": "10 тренировочных дней всего", "icon": "🎯", "metric": "total", "goal": 10, "image": None},
    {"key": "total_25",      "title": "Четверть сотни",   "desc": "25 тренировочных дней всего", "icon": "🚀", "metric": "total", "goal": 25, "image": None},
    {"key": "total_50",      "title": "Полусотня",        "desc": "50 тренировочных дней всего", "icon": "🏆", "metric": "total", "goal": 50, "image": None},
    {"key": "total_100",     "title": "Сотня",            "desc": "100 тренировочных дней всего", "icon": "💯", "metric": "total", "goal": 100, "image": None},
    {"key": "long_workout",  "title": "Марафонец",        "desc": "Тренировка длилась больше 1,5 часов", "icon": "⏱️", "metric": "long_workout", "goal": 1, "image": None},
    {"key": "week_workouts", "title": "Три за неделю",     "desc": "3 тренировки за одну неделю", "icon": "🗓️", "metric": "week_workouts", "goal": 3, "image": None},
    {"key": "month_12",      "title": "Дюжина за месяц",   "desc": "12 тренировок за один месяц", "icon": "📆", "metric": "month_workouts", "goal": 12, "image": None},
]


def _activity_dates(conn: psycopg.Connection):
    """Все даты, когда была активность (упражнения, кардио или запись дня)."""
    rows = conn.execute(
        """
        SELECT DISTINCT date FROM (
            SELECT date FROM exercises
            UNION
            SELECT date FROM cardio_sessions
            UNION
            SELECT date FROM workout_days
        ) t ORDER BY date
        """
    ).fetchall()
    seen = set()
    for r in rows:
        try:
            isinstance(r["date"], str) and len(r["date"]) == 10
        except Exception:
            continue
        if len(r["date"]) == 10:
            seen.add(r["date"])
    return sorted(seen)


def _streaks(dates):
    """(текущая серия, лучшая серия) из отсортированного списка YYYY-MM-DD."""
    from datetime import timedelta
    if not dates:
        return 0, 0
    best = 1
    run = 1
    for i in range(1, len(dates)):
        try:
            prev_d = datetime.strptime(dates[i - 1], "%Y-%m-%d")
            cur_d = datetime.strptime(dates[i], "%Y-%m-%d")
        except ValueError:
            run = 1
            continue
        if (cur_d - prev_d).days == 1:
            run += 1
            if run > best:
                best = run
        else:
            run = 1
    # текущая серия: считаем от последней даты назад
    cur = 0
    day = datetime.strptime(dates[-1], "%Y-%m-%d")
    dset = set(dates)
    while day.strftime("%Y-%m-%d") in dset:
        cur += 1
        day -= timedelta(days=1)
    return cur, best


@app.get("/api/achievements")
def get_achievements():
    """Достижения: стрики, общее число дней, подходы, объём + рекорды (PR) по упражнениям."""
    conn = get_db()
    try:
        dates = _activity_dates(conn)
        cur_streak, best_streak = _streaks(dates)
        totals = conn.execute(
            """
            SELECT
                COUNT(DISTINCT date) AS days,
                COALESCE(SUM(sets), 0) AS sets,
                COALESCE(SUM(COALESCE(sets,0)*COALESCE(reps,0)*COALESCE(weight,0)), 0) AS volume
            FROM exercises
            """
        ).fetchone()
        total_days = len(dates)
        total_sets = int(totals["sets"] or 0)
        total_volume = round(float(totals["volume"] or 0), 1)

        # Есть ли тренировка длиной более 1,5 часа (90 минут) по границам времени дня
        long_workout = 0
        wd_rows = conn.execute(
            "SELECT started_at, finished_at FROM workout_days WHERE started_at IS NOT NULL AND finished_at IS NOT NULL"
        ).fetchall()
        for r in wd_rows:
            try:
                sh, sm = map(int, r["started_at"].split(":"))
                fh, fm = map(int, r["finished_at"].split(":"))
                mins = (fh * 60 + fm) - (sh * 60 + sm)
                if mins >= 90:
                    long_workout = 1
                    break
            except Exception:
                continue

        # Максимум активных дней за календарную неделю (Пн–Вс)
        week_workouts = 0
        if dates:
            from datetime import date as _date
            week_offsets = {}
            for ds in dates:
                y, m, d = map(int, ds.split("-"))
                dt = _date(y, m, d)
                week_start = dt - timedelta(days=dt.weekday())
                week_offsets[week_start] = week_offsets.get(week_start, 0) + 1
            week_workouts = max(week_offsets.values(), default=0)

        # Максимум активных дней за календарный месяц
        month_workouts = 0
        if dates:
            month_counts = {}
            for ds in dates:
                ym = ds[:7]
                month_counts[ym] = month_counts.get(ym, 0) + 1
            month_workouts = max(month_counts.values(), default=0)

        metrics = {
            "total": total_days,
            "streak": best_streak,          # для ачивок серии используем лучшую (рекордную) серию
            "sets": total_sets,
            "volume_kg": total_volume,
            "long_workout": long_workout,
            "week_workouts": week_workouts,
            "month_workouts": month_workouts,
        }

        items = []
        for a in ACHIEVEMENTS:
            val = metrics.get(a["metric"], 0)
            items.append({
                "key": a["key"],
                "title": a["title"],
                "desc": a["desc"],
                "icon": a["icon"],
                "image": a["image"],
                "metric": a["metric"],
                "goal": a["goal"],
                "current": val,
                "earned": val >= a["goal"],
            })

        # Рекорды (PR): наибольший вес по каждому упражнению
        pr_rows = conn.execute(
            """
            SELECT name_key, name, weight, date
            FROM exercises
            WHERE weight IS NOT NULL
            ORDER BY name_key, weight DESC, date DESC
            """
        ).fetchall()
        pr_map = {}
        for r in pr_rows:
            if r["name_key"] not in pr_map:
                pr_map[r["name_key"]] = {"name": r["name"], "weight": r["weight"], "date": r["date"]}
        pr_list = sorted(
            ({"name_key": k, "name": v["name"], "weight": v["weight"], "date": v["date"],
              "image": None}
             for k, v in pr_map.items()),
            key=lambda x: x["weight"], reverse=True,
        )[:10]

        return {
            "achievements": items,
            "current_streak": cur_streak,
            "best_streak": best_streak,
            "total_days": total_days,
            "total_volume": total_volume,
            "prs": pr_list,
        }
    finally:
        conn.close()


@app.get("/", include_in_schema=False)
def serve_index():
    if not os.path.exists(INDEX_HTML_PATH):
        raise HTTPException(
            500,
            f"Файл index.html не найден рядом с main.py (ожидался: {INDEX_HTML_PATH})"
        )
    return FileResponse(INDEX_HTML_PATH, media_type="text/html")


@app.get("/analytics.html", include_in_schema=False)
def serve_analytics():
    path = os.path.join(BASE_DIR, "analytics.html")
    if not os.path.exists(path):
        raise HTTPException(
            500,
            f"Файл analytics.html не найден рядом с main.py (ожидался: {path})"
        )
    return FileResponse(path, media_type="text/html")


@app.get("/icon-analytics.png", include_in_schema=False)
def serve_analytics_icon():
    icon = os.path.join(BASE_DIR, "icon-analytics.png")
    if not os.path.exists(icon):
        raise HTTPException(404, "Иконка аналитики не найдена")
    return FileResponse(icon, media_type="image/png")


@app.get("/icon-180.png", include_in_schema=False)
def serve_icon():
    icon = os.path.join(BASE_DIR, "icon-180.png")
    if not os.path.exists(icon):
        raise HTTPException(404, "Иконка не найдена")
    return FileResponse(icon, media_type="image/png")