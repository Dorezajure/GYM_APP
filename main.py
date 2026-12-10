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
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS nutrition_goal (
                id           SERIAL PRIMARY KEY,
                sex          TEXT NOT NULL,           -- male | female
                age          INTEGER NOT NULL,
                height_cm    DOUBLE PRECISION NOT NULL,
                weight_kg    DOUBLE PRECISION NOT NULL,
                activity     TEXT NOT NULL,           -- low | medium | high
                goal         TEXT NOT NULL,           -- cut | maintain | bulk
                calories     INTEGER NOT NULL,
                protein_g    INTEGER NOT NULL,
                fat_g        INTEGER NOT NULL,
                carbs_g      INTEGER NOT NULL,
                updated_at   TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS nutrition_foods (
                id          SERIAL PRIMARY KEY,
                name        TEXT NOT NULL UNIQUE,
                category    TEXT NOT NULL,             -- breakfast|lunch|dinner|snack
                grams       DOUBLE PRECISION NOT NULL,
                calories    INTEGER NOT NULL,
                protein_g   DOUBLE PRECISION NOT NULL,
                fat_g       DOUBLE PRECISION NOT NULL,
                carbs_g     DOUBLE PRECISION NOT NULL,
                emoji       TEXT,
                image_path  TEXT
            )
            """
        )
        ensure_column(conn, "exercises",    "reps_detail",  "TEXT")
        ensure_column(conn, "workout_days", "body_weight",  "DOUBLE PRECISION")
        ensure_column(conn, "workout_days", "workout_type", "TEXT")
        ensure_column(conn, "workout_days", "difficulty",   "TEXT")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS nutrition_products (
                id          SERIAL PRIMARY KEY,
                name        TEXT NOT NULL UNIQUE,
                category    TEXT NOT NULL,             -- mясо|рыба|молочка|крупы|...
                kcal_100    DOUBLE PRECISION NOT NULL, -- ккал на 100 г
                protein_100 DOUBLE PRECISION NOT NULL, -- белки на 100 г
                fat_100     DOUBLE PRECISION NOT NULL, -- жиры на 100 г
                carbs_100   DOUBLE PRECISION NOT NULL  -- углеводы на 100 г
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS nutrition_entries (
                id          SERIAL PRIMARY KEY,
                date        TEXT NOT NULL,
                product_id  INTEGER NOT NULL REFERENCES nutrition_products(id),
                grams       DOUBLE PRECISION NOT NULL,
                created_at  TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS nutrition_prices (
                id          SERIAL PRIMARY KEY,
                store_key   TEXT NOT NULL,          -- 'komandor','magnit',...
                store_name  TEXT NOT NULL,          -- 'Командор №357 (Красноярск)'
                product     TEXT NOT NULL,          -- категория/продукт
                title       TEXT NOT NULL,          -- название в магазине
                price       DOUBLE PRECISION,       -- цена за упаковку
                price_per_kilo DOUBLE PRECISION,    -- цена за 1 кг
                protein_100 DOUBLE PRECISION,       -- белок на 100 г
                price_per_100g_protein DOUBLE PRECISION,
                photo       TEXT,
                link        TEXT,
                collected_at TEXT NOT NULL
            )
            """
        )
        ensure_column(conn, "nutrition_prices", "protein_pack", "DOUBLE PRECISION")
        ensure_column(conn, "nutrition_prices", "pack_g", "DOUBLE PRECISION")
        ensure_column(conn, "nutrition_prices", "is_weight", "BOOLEAN DEFAULT FALSE")
        ensure_column(conn, "nutrition_prices", "fat_100", "DOUBLE PRECISION")
        ensure_column(conn, "nutrition_prices", "carbs_100", "DOUBLE PRECISION")
        ensure_column(conn, "nutrition_prices", "fat_pack", "DOUBLE PRECISION")
        ensure_column(conn, "nutrition_prices", "carbs_pack", "DOUBLE PRECISION")
        _seed_nutrition_foods(conn)
        _seed_nutrition_products(conn)
        conn.commit()
    finally:
        conn.close()


def _seed_nutrition_foods(conn: psycopg.Connection) -> None:
    """Заполнить справочник блюд, если он пуст (сид на старте)."""
    cnt = conn.execute("SELECT COUNT(*) AS c FROM nutrition_foods").fetchone()["c"]
    if cnt:
        return
    foods = [
        ("Овсянка с бананом и мёдом", "breakfast", 280, 320, 11, 6, 54, "🥣", "/static/foods/oatmeal-breakfast.jpg"),
        ("Омлет со шпинатом и помидорами", "breakfast", 250, 290, 22, 18, 6, "🍳", "/static/foods/omelet-breakfast.jpg"),
        ("Куриная грудка с рисом и брокколи", "lunch", 400, 520, 48, 12, 48, "🍗", "/static/foods/chicken-rice-lunch.jpg"),
        ("Тушёная чечевица с овощами", "lunch", 350, 380, 18, 6, 58, "🍲", "/static/foods/lentil-stew-lunch.jpg"),
        ("Запечённая рыба с картофелем", "dinner", 350, 460, 34, 14, 38, "🐟", "/static/foods/fish-potato-dinner.jpg"),
        ("Говядина с гречкой и овощами", "dinner", 380, 540, 42, 18, 42, "🥩", "/static/foods/beef-rice-dinner.jpg"),
        ("Творог с ягодами и мёдом", "snack", 200, 210, 22, 6, 18, "🥛", "/static/foods/cottage-cheese-snack.jpg"),
        ("Орехи (миндаль, грецкий, кешью)", "snack", 50, 300, 9, 26, 9, "🥜", "/static/foods/nuts-snack.jpg"),
        ("Протеиновый коктейль с бананом", "snack", 300, 240, 28, 4, 24, "🥤", "/static/foods/protein-shake-snack.jpg"),
        # Второй выбор по категориям (без фото — показывается эмодзи)
        ("Гречка с грибами и луком", "breakfast", 260, 340, 12, 10, 48, "🍚", None),
        ("Творожная запеканка с изюмом", "breakfast", 250, 310, 21, 9, 32, "🍮", None),
        ("Роллы с тунцом (домашние)", "lunch", 320, 430, 24, 11, 58, "🍣", None),
        ("Паста с курицей и сливочным соусом", "lunch", 380, 560, 34, 18, 60, "🍝", None),
        ("Лосось со спаржей", "dinner", 300, 480, 40, 24, 14, "🍣", None),
        ("Рататуй с киноа", "dinner", 340, 390, 14, 15, 52, "🍆", None),
        ("Йогурт с гранолой", "snack", 220, 250, 14, 8, 30, "🥣", None),
        ("Сырные палочки с зеленью", "snack", 90, 270, 13, 18, 10, "🧀", None),
    ]
    for (name, cat, grams, kcal, prot, fat, carb, emoji, img) in foods:
        conn.execute(
            """
            INSERT INTO nutrition_foods
                (name, category, grams, calories, protein_g, fat_g, carbs_g, emoji, image_path)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (name, cat, grams, kcal, prot, fat, carb, emoji, img),
        )


def _seed_nutrition_products(conn: psycopg.Connection) -> None:
    """Заполнить справочник продуктов (КБЖУ на 100 г), если он пуст."""
    cnt = conn.execute("SELECT COUNT(*) AS c FROM nutrition_products").fetchone()["c"]
    if cnt:
        return
    # (name, category, kcal, protein, fat, carbs)  — всё на 100 г
    products = [
        # --- Крупы и зерновые ---
        ("Гречка отварная", "крупы", 110, 3, 1, 21),
        ("Рис белый отварной", "крупы", 116, 2, 0.3, 25),
        ("Овсянка на воде", "крупы", 88, 3, 1.7, 15),
        ("Овсянка на молоке", "крупы", 102, 3.5, 3, 14),
        ("Перловка отварная", "крупы", 109, 2.3, 0.4, 22),
        ("Пшено отварное", "крупы", 90, 2.9, 0.8, 19),
        ("Ячневая каша", "крупы", 76, 2.3, 0.3, 16),
        ("Кукурузная каша", "крупы", 86, 2, 0.6, 18),
        ("Манная каша на молоке", "крупы", 98, 3, 3.2, 15),
        ("Киноа отварное", "крупы", 120, 4.4, 1.9, 21),
        ("Булгур отварной", "крупы", 83, 3.1, 0.2, 18),
        ("Горох отварной", "крупы", 60, 4.8, 0.4, 11),
        ("Чечевица отварная", "крупы", 116, 9, 0.4, 20),
        ("Фасоль красная отварная", "крупы", 93, 6.6, 0.5, 16),
        ("Макароны отварные", "крупы", 131, 5, 1.1, 25),
        ("Макароны из твёрдых сортов", "крупы", 150, 5.8, 1.2, 29),
        ("Паста с томатным соусом", "крупы", 110, 3.5, 2, 19),

        # --- Мясо и птица ---
        ("Куриная грудка варёная", "мясо", 135, 29, 1.9, 0),
        ("Куриная грудка запечённая", "мясо", 146, 30, 2.3, 0.5),
        ("Куриная грудка жареная", "мясо", 165, 29, 4.5, 0.5),
        ("Куриное филе тушёное", "мясо", 140, 27, 3, 1),
        ("Куриное бедро запечённое", "мясо", 190, 24, 10, 0.5),
        ("Куриное бедро жареное", "мясо", 210, 23, 13, 0.5),
        ("Куриная голень", "мясо", 175, 22, 9, 0.5),
        ("Куриные крылышки запечённые", "мясо", 240, 21, 17, 0.5),
        ("Куриная печень тушёная", "мясо", 150, 22, 6, 1),
        ("Индейка филе запечённое", "мясо", 140, 29, 2.5, 0.5),
        ("Индейка филе варёное", "мясо", 130, 28, 1.5, 0.5),
        ("Говядина отварная", "мясо", 175, 26, 8, 0),
        ("Говядина тушёная", "мясо", 190, 25, 10, 1),
        ("Говядина жареная", "мясо", 230, 24, 15, 0.5),
        ("Стейк из говядины", "мясо", 250, 25, 17, 0.5),
        ("Говяжий фарш жареный", "мясо", 220, 24, 14, 0.5),
        ("Котлета говяжья", "мясо", 210, 22, 13, 5),
        ("Телятина отварная", "мясо", 130, 29, 2, 0),
        ("Свинина нежирная отварная", "мясо", 200, 22, 12, 0),
        ("Свинина жареная", "мясо", 260, 22, 19, 0),
        ("Свиная отбивная", "мясо", 280, 22, 21, 1),
        ("Свинина тушёная", "мясо", 240, 19, 18, 1),
        ("Баранина жареная", "мясо", 300, 22, 23, 0),
        ("Баранина тушёная", "мясо", 260, 21, 19, 2),
        ("Кролик тушёный", "мясо", 170, 26, 7, 1),

        # --- Рыба и морепродукты ---
        ("Минтай отварной", "рыба", 79, 17, 1, 0),
        ("Минтай жареный", "рыба", 110, 17, 4, 2),
        ("Треска запечённая", "рыба", 90, 19, 1, 0.5),
        ("Треска жареная", "рыба", 130, 18, 5, 2),
        ("Горбуша запечённая", "рыба", 145, 23, 5, 0.5),
        ("Лосось/сёмга запечённая", "рыба", 208, 22, 13, 0.5),
        ("Лосось слабосолёный", "рыба", 205, 22, 12, 0.5),
        ("Скумбрия запечённая", "рыба", 200, 18, 14, 0.5),
        ("Скумбрия солёная", "рыба", 220, 18, 16, 0.5),
        ("Сельдь солёная", "рыба", 217, 17, 16, 0),
        ("Камбала запечённая", "рыба", 100, 15, 4, 0.5),
        ("Щука отварная", "рыба", 82, 18, 1, 0),
        ("Судак запечённый", "рыба", 95, 19, 2, 0.5),
        ("Форель запечённая", "рыба", 190, 20, 12, 0.5),
        ("Тунец консерв. в собственном соку", "рыба", 96, 21, 1, 0),
        ("Кальмары отварные", "рыба", 100, 18, 2, 3),
        ("Креветки варёные", "рыба", 95, 19, 1.5, 0.5),
        ("Крабовые палочки", "рыба", 90, 6, 1.5, 12),

        # --- Яйца и блюда из яиц ---
        ("Яйцо куриное варёное (1 шт)", "яйца", 158, 12.6, 11, 0.7),
        ("Яйцо жареное (2 шт)", "яйца", 190, 13, 15, 1),
        ("Омлет из 2 яиц", "яйца", 150, 11, 11, 1.5),
        ("Омлет с помидорами", "яйца", 145, 10, 10, 3),
        ("Яичница с беконом", "яйца", 260, 12, 22, 2),
        ("Яичница с колбасой", "яйца", 230, 12, 19, 2),
        ("Яйцо пашот", "яйца", 155, 12, 11, 0.7),
        ("Варёное яйцо всмятку", "яйца", 158, 12.6, 11, 0.7),

        # --- Молочные продукты ---
        ("Молоко 2,5%", "молочка", 54, 3, 2.5, 4.7),
        ("Молоко 3,2%", "молочка", 60, 3, 3.2, 4.7),
        ("Молоко 1%", "молочка", 42, 3.3, 1, 4.8),
        ("Кефир 2,5%", "молочка", 53, 3, 2.5, 4),
        ("Кефир 1%", "молочка", 38, 3, 1, 4),
        ("Йогурт натуральный 2%", "молочка", 60, 4, 2, 5),
        ("Йогурт с ягодами", "молочка", 90, 3, 1.5, 16),
        ("Греческий йогурт", "молочка", 67, 10, 0.5, 4),
        ("Творог 5%", "молочка", 121, 17, 5, 3),
        ("Творог 9%", "молочка", 145, 16, 9, 3),
        ("Творог обезжиренный", "молочка", 84, 18, 0.5, 3),
        ("Творог со сметаной", "молочка", 130, 12, 6, 4),
        ("Сметана 15%", "молочка", 158, 2.6, 15, 3),
        ("Сметана 20%", "молочка", 206, 2.4, 20, 3),
        ("Сметана 10%", "молочка", 115, 3, 10, 3),
        ("Ряженка 2,5%", "молочка", 54, 3, 2.5, 4.2),
        ("Сыр твёрдый (Российский)", "молочка", 350, 24, 29, 0),
        ("Сыр Пармезан", "молочка", 400, 33, 28, 4),
        ("Сыр Моцарелла", "молочка", 240, 22, 15, 4),
        ("Сыр плавленый", "молочка", 250, 16, 19, 4),
        ("Сыр Сулугуни", "молочка", 290, 20, 24, 0.5),
        ("Адыгейский сыр", "молочка", 240, 18, 18, 1),
        ("Масло сливочное", "молочка", 748, 0.5, 82, 0.8),
        ("Сливочное масло 72%", "молочка", 665, 0.8, 72, 1),
        ("Топлёное масло", "молочка", 880, 0.3, 98, 0),
        ("Простокваша 2,5%", "молочка", 53, 2.8, 2.5, 4),

        # --- Овощи, зелень, грибы ---
        ("Картофель отварной", "овощи", 82, 2, 0.4, 17),
        ("Картофель пюре", "овощи", 90, 2, 2, 16),
        ("Картофель жареный", "овощи", 190, 2.8, 9, 24),
        ("Картофель фри", "овощи", 310, 3.4, 15, 41),
        ("Кабачок тушёный", "овощи", 40, 1, 2, 5),
        ("Кабачки жареные", "овощи", 88, 1, 6, 7),
        ("Баклажаны жареные", "овощи", 90, 1, 6, 8),
        ("Баклажан тушёный", "овощи", 45, 1, 2, 6),
        ("Капуста белокочанная свежая", "овощи", 27, 1.8, 0.1, 5),
        ("Капуста тушёная", "овощи", 55, 1.5, 2.5, 7),
        ("Цветная капуста отварная", "овощи", 29, 2.5, 0.3, 4),
        ("Брокколи отварная", "овощи", 28, 3, 0.4, 4),
        ("Огурцы свежие", "овощи", 15, 0.8, 0.1, 3),
        ("Помидоры свежие", "овощи", 20, 0.9, 0.2, 3.5),
        ("Помидоры черри", "овощи", 18, 0.9, 0.2, 3),
        ("Перец болгарский", "овощи", 27, 1.3, 0.1, 6),
        ("Морковь сырая", "овощи", 32, 1.3, 0.1, 7),
        ("Морковь тушёная", "овощи", 45, 1, 2, 7),
        ("Свёкла отварная", "овощи", 44, 1.7, 0.1, 8),
        ("Лук репчатый", "овощи", 40, 1.4, 0.2, 8),
        ("Лук жареный", "овощи", 180, 2, 14, 12),
        ("Чеснок", "овощи", 149, 6.4, 0.5, 30),
        ("Тыква запечённая", "овощи", 45, 1, 0.5, 9),
        ("Репа отварная", "овощи", 22, 1, 0.1, 5),
        ("Редька", "овощи", 21, 1.2, 0.1, 4),
        ("Сельдерей", "овощи", 14, 0.7, 0.1, 3),
        ("Шпинат свежий", "овощи", 22, 2.9, 0.4, 2),
        ("Руккола", "овощи", 25, 2.6, 0.7, 2),
        ("Салат листовой", "овощи", 15, 1.4, 0.2, 2),
        ("Кукуруза консервированная", "овощи", 86, 3, 1, 19),
        ("Горошек зелёный консерв.", "овощи", 68, 4, 0.5, 12),
        ("Шампиньоны жареные", "овощи", 90, 7, 6, 3),
        ("Шампиньоны тушёные", "овощи", 60, 6, 3, 4),
        ("Вешенки жареные", "овощи", 80, 6, 5, 4),

        # --- Фрукты и ягоды ---
        ("Яблоко", "фрукты", 47, 0.4, 0.4, 9.8),
        ("Банан", "фрукты", 89, 1.5, 0.3, 21),
        ("Апельсин", "фрукты", 43, 0.9, 0.2, 11),
        ("Мандарин", "фрукты", 53, 0.8, 0.3, 13),
        ("Груша", "фрукты", 57, 0.4, 0.3, 15),
        ("Персик", "фрукты", 39, 0.9, 0.2, 10),
        ("Слива", "фрукты", 46, 0.7, 0.3, 11),
        ("Абрикос", "фрукты", 48, 0.9, 0.1, 11),
        ("Виноград", "фрукты", 69, 0.7, 0.2, 18),
        ("Клубника", "фрукты", 33, 0.7, 0.3, 8),
        ("Малина", "фрукты", 52, 1.2, 0.7, 12),
        ("Черника", "фрукты", 57, 0.7, 0.3, 14),
        ("Вишня", "фрукты", 50, 1, 0.3, 12),
        ("Киви", "фрукты", 61, 1.1, 0.5, 15),
        ("Ананас", "фрукты", 50, 0.5, 0.1, 13),
        ("Арбуз", "фрукты", 30, 0.6, 0.2, 8),
        ("Дыня", "фрукты", 34, 0.8, 0.2, 8),
        ("Гранат", "фрукты", 83, 1.7, 1.2, 18),
        ("Авокадо", "фрукты", 160, 2, 15, 9),
        ("Лимон", "фрукты", 29, 1.1, 0.3, 9),

        # --- Орехи, сухофрукты, семена ---
        ("Миндаль", "орехи", 579, 21, 49, 22),
        ("Грецкие орехи", "орехи", 654, 15, 65, 14),
        ("Фундук", "орехи", 628, 15, 61, 17),
        ("Кешью", "орехи", 553, 18, 44, 30),
        ("Арахис", "орехи", 567, 26, 49, 16),
        ("Фисташки", "орехи", 562, 20, 45, 28),
        ("Кедровые орехи", "орехи", 630, 14, 61, 20),
        ("Семечки подсолнуха", "орехи", 584, 21, 51, 12),
        ("Семена льна", "орехи", 534, 18, 42, 29),
        ("Семена чиа", "орехи", 486, 17, 31, 42),
        ("Изюм", "орехи", 299, 3, 0.6, 79),
        ("Курага", "орехи", 241, 5, 0.5, 62),
        ("Чернослив", "орехи", 240, 2.2, 0.4, 64),
        ("Финики", "орехи", 282, 2.5, 0.5, 75),
        ("Тыквенные семечки", "орехи", 559, 30, 49, 11),

        # --- Хлеб, выпечка, крупы-гарниры ---
        ("Хлеб белый", "выпечка", 265, 8, 3, 49),
        ("Хлеб ржаной", "выпечка", 205, 6.6, 1.2, 40),
        ("Хлеб цельнозерновой", "выпечка", 220, 9, 3, 42),
        ("Хлеб бородинский", "выпечка", 208, 6.9, 1.1, 40),
        ("Батон", "выпечка", 266, 7.7, 2.9, 51),
        ("Лаваш тонкий", "выпечка", 275, 9, 1.5, 56),
        ("Тост из тост-хлеба", "выпечка", 270, 8, 3.5, 50),
        ("Сухарики", "выпечка", 350, 11, 5, 65),
        ("Печенье овсяное", "выпечка", 400, 7, 15, 62),
        ("Печенье галетное", "выпечка", 385, 9, 8, 70),
        ("Булочка сдобная", "выпечка", 330, 8, 10, 52),
        ("Круассан", "выпечка", 406, 8, 21, 46),
        ("Блины (на молоке)", "выпечка", 230, 6, 10, 30),
        ("Оладьи", "выпечка", 250, 7, 11, 32),
        ("Сырники", "выпечка", 230, 14, 11, 17),
        ("Ватрушка с творогом", "выпечка", 270, 9, 10, 36),

        # --- Сладости ---
        ("Молочный шоколад", "сладости", 535, 7, 30, 59),
        ("Тёмный шоколад 70%", "сладости", 539, 8, 36, 48),
        ("Горький шоколад", "сладости", 539, 8, 36, 48),
        ("Мармелад", "сладости", 324, 0.4, 0, 79),
        ("Зефир", "сладости", 300, 0.8, 0, 74),
        ("Пастила", "сладости", 310, 0.5, 0, 76),
        ("Конфеты шоколадные", "сладости", 520, 5, 30, 58),
        ("Карамель", "сладости", 380, 0, 0.1, 94),
        ("Ирис", "сладости", 460, 5, 15, 78),
        ("Вафли", "сладости", 450, 5, 22, 60),
        ("Халва", "сладости", 520, 12, 30, 54),
        ("Козинаки", "сладости", 510, 12, 27, 58),
        ("Торт бисквитный", "сладости", 360, 5, 15, 55),
        ("Пирожное", "сладости", 400, 5, 20, 50),
        ("Эклер", "сладости", 350, 5, 24, 30),
        ("Варенье клубничное", "сладости", 250, 0.3, 0.1, 62),
        ("Медовый пряник", "сладости", 340, 5, 6, 68),
        ("Печенье песочное", "сладости", 430, 6, 16, 66),
        ("Нуга", "сладости", 400, 4, 12, 72),
        ("Мороженое пломбир", "сладости", 230, 3.5, 15, 20),
        ("Сгущённое молоко", "сладости", 320, 7, 8, 56),

        # --- Готовые блюда ---
        ("Борщ (porция 350 г)", "блюда", 30, 2, 1, 4),
        ("Щи (порция 350 г)", "блюда", 25, 1.8, 0.9, 3),
        ("Солянка (порция 350 г)", "блюда", 62, 4, 3, 4),
        ("Куриный суп (порция 350 г)", "блюда", 40, 3, 1.5, 3),
        ("Грибной суп (порция 350 г)", "блюда", 42, 2.5, 2, 4),
        ("Овощной суп (порция 350 г)", "блюда", 28, 1.5, 1, 4),
        ("Гороховый суп (порция 350 г)", "блюда", 55, 3.5, 1.5, 7),
        ("Уха (порция 350 г)", "блюда", 40, 4, 1, 3),
        ("Пельмени отварные", "блюда", 230, 11, 12, 22),
        ("Пельмени жареные", "блюда", 290, 11, 18, 22),
        ("Вареники с картошкой", "блюда", 180, 5, 4, 32),
        ("Вареники с творогом", "блюда", 200, 8, 6, 29),
        ("Макароны по-флотски", "блюда", 180, 10, 9, 16),
        ("Макароны с сыром", "блюда", 180, 8, 8, 20),
        ("Плов с курицей", "блюда", 170, 9, 5, 22),
        ("Плов с говядиной", "блюда", 185, 10, 7, 20),
        ("Голубцы с мясом", "блюда", 130, 8, 7, 9),
        ("Тефтели в соусе", "блюда", 190, 12, 11, 9),
        ("Котлета куриная", "блюда", 180, 15, 9, 8),
        ("Котлета свиная", "блюда", 260, 16, 21, 4),
        ("Шницель", "блюда", 280, 18, 22, 3),
        ("Отбивная куриная", "блюда", 190, 17, 12, 3),
        ("Бефстроганов", "блюда", 210, 16, 15, 3),
        ("Гуляш из говядины", "блюда", 180, 15, 11, 4),
        ("Салат оливье", "блюда", 200, 5, 15, 11),
        ("Салат цезарь с курицей", "блюда", 170, 12, 12, 5),
        ("Салат греческий", "блюда", 130, 3, 11, 4),
        ("Винегрет", "блюда", 80, 1.5, 3, 11),
        ("Салат из свежих овощей", "блюда", 60, 1.5, 4, 5),
        ("Сельдь под шубой", "блюда", 190, 6, 14, 11),
        ("Каша рисовая на молоке", "блюда", 98, 3, 3.2, 15),
        ("Паста Болоньезе", "блюда", 140, 8, 6, 14),
        ("Ризотто с грибами", "блюда", 120, 4, 3, 19),
        ("Лазанья с мясом", "блюда", 180, 11, 8, 17),

        # --- Соусы, добавки ---
        ("Сметана 15% (соус)", "соусы", 158, 2.6, 15, 3),
        ("Майонез", "соусы", 680, 2.4, 75, 5),
        ("Кетчуп", "соусы", 100, 1.5, 0.4, 22),
        ("Оливковое масло", "соусы", 898, 0, 100, 0),
        ("Подсолнечное масло", "соусы", 884, 0, 99, 0),
        ("Растительное масло", "соусы", 884, 0, 99, 0),
        ("Мёд", "соусы", 304, 0.3, 0, 82),
        ("Сахар", "соусы", 387, 0, 0, 100),
        ("Сырный соус", "соусы", 200, 8, 17, 4),
        ("Соевый соус", "соусы", 50, 7, 0, 5),
        ("Горчица", "соусы", 66, 4, 3, 5),

        # --- Напитки ---
        ("Чай без сахара", "напитки", 1, 0, 0, 0.3),
        ("Кофе без сахара (чёрный)", "напитки", 2, 0.1, 0, 0),
        ("Кофе с молоком и сахаром", "напитки", 30, 1.5, 1.5, 3),
        ("Какао на молоке", "напитки", 80, 3, 3, 12),
        ("Сок апельсиновый", "напитки", 45, 0.7, 0.2, 10),
        ("Сок яблочный", "напитки", 46, 0.1, 0.1, 11),
        ("Квас", "напитки", 27, 0.2, 0, 5),
        ("Компот из сухофруктов", "напитки", 60, 0.2, 0, 15),
        ("Морс клюквенный", "напитки", 40, 0.1, 0, 10),
        ("Газировка сладкая", "напитки", 42, 0, 0, 10.6),
        ("Молоко 2,5% (напиток)", "напитки", 54, 3, 2.5, 4.7),
        ("Кефир 1% (напиток)", "напитки", 38, 3, 1, 4),
        ("Смузи из ягод", "напитки", 50, 1, 0.5, 11),
        ("Пиво светлое", "напитки", 45, 0.5, 0, 3),
        ("Красное вино", "напитки", 85, 0.1, 0, 2.6),
    ]

    for (name, cat, kcal, prot, fat, carb) in products:
        conn.execute(
            """
            INSERT INTO nutrition_products
                (name, category, kcal_100, protein_100, fat_100, carbs_100)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (name, cat, kcal, prot, fat, carb),
        )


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


class GoalIn(BaseModel):
    sex: str
    age: int
    height_cm: float
    weight_kg: float
    activity: str
    goal: str


class ProductEntryIn(BaseModel):
    date: str
    product_id: int
    grams: float


class PlanRequestIn(BaseModel):
    categories: list[str]
    days: int = 7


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
def get_weights(year: int, month: Optional[int] = None):
    """Веса тела. Если month не задан — все замеры за указанный год (для годового графика)."""
    conn = get_db()
    try:
        if month is None:
            rows = conn.execute(
                """
                SELECT date, body_weight FROM workout_days
                WHERE substr(date, 1, 4) = substr(%s, 1, 4) AND body_weight IS NOT NULL
                ORDER BY date
                """,
                (str(year),),
            ).fetchall()
        else:
            if not 1 <= month <= 12:
                raise HTTPException(400, "Месяц должен быть от 1 до 12")
            prefix = f"{year:04d}-{month:02d}"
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


# ---------------------------------------------------------------- API: питание
@app.get("/api/nutrition/goal")
def get_nutrition_goal():
    """Норма КБЖУ пользователя (последняя сохранённая)."""
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT * FROM nutrition_goal ORDER BY id DESC LIMIT 1"
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return None
    return dict(row)


def _calc_bju(sex: str, age: int, height_cm: float, weight_kg: float,
              activity: str, goal: str) -> dict:
    """Миффлин-Сан-Жеор: базовый расход + коэффициент активности + цель."""
    s = 5 if sex == "male" else -161
    bmr = 10 * weight_kg + 6.25 * height_cm - 5 * age + s
    act_map = {"low": 1.2, "medium": 1.55, "high": 1.725}
    tdee = bmr * act_map.get(activity, 1.55)
    goal_map = {"cut": -350, "maintain": 0, "bulk": 350}
    calories = int(round(tdee + goal_map.get(goal, 0)))
    protein_g = int(round({"cut": 2.2, "maintain": 1.8, "bulk": 2.0}[goal] * weight_kg))
    fat_g = int(round(0.9 * weight_kg))
    carbs_g = max(0, int(round(max(0, calories - (protein_g * 4 + fat_g * 9)) / 4)))
    return {"calories": calories, "protein_g": protein_g,
            "fat_g": fat_g, "carbs_g": carbs_g}


@app.post("/api/nutrition/goal")
def save_nutrition_goal(payload: GoalIn):
    if payload.sex not in ("male", "female"):
        raise HTTPException(400, "Пол должен быть male или female")
    if not (10 <= payload.age <= 120):
        raise HTTPException(400, "Некорректный возраст")
    if not (100 <= payload.height_cm <= 250):
        raise HTTPException(400, "Некорректный рост")
    if not (30 <= payload.weight_kg <= 300):
        raise HTTPException(400, "Некорректный вес")
    if payload.activity not in ("low", "medium", "high"):
        raise HTTPException(400, "Некорректная активность")
    if payload.goal not in ("cut", "maintain", "bulk"):
        raise HTTPException(400, "Некорректная цель")
    norm = _calc_bju(payload.sex, payload.age, payload.height_cm,
                     payload.weight_kg, payload.activity, payload.goal)
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO nutrition_goal
                (sex, age, height_cm, weight_kg, activity, goal,
                 calories, protein_g, fat_g, carbs_g, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (payload.sex, payload.age, payload.height_cm, payload.weight_kg,
             payload.activity, payload.goal,
             norm["calories"], norm["protein_g"], norm["fat_g"], norm["carbs_g"],
             datetime.now().isoformat(timespec="seconds")),
        )
        conn.commit()
    finally:
        conn.close()
    return {**payload.dict(), **norm}


@app.get("/api/nutrition/foods")
def list_nutrition_foods(category: Optional[str] = None):
    """Справочник блюд. Можно фильтровать по category."""
    conn = get_db()
    try:
        if category:
            rows = conn.execute(
                "SELECT * FROM nutrition_foods WHERE category = %s ORDER BY id",
                (category,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM nutrition_foods ORDER BY id"
            ).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


@app.get("/api/nutrition/products")
def search_products(q: str = "", category: Optional[str] = None, limit: int = 30):
    """Поиск продуктов в справочнике по названию и/или категории."""
    conn = get_db()
    try:
        sql = "SELECT * FROM nutrition_products WHERE 1=1"
        params = []
        if q:
            sql += " AND name ILIKE %s"
            params.append(f"%{q}%")
        if category:
            sql += " AND category = %s"
            params.append(category)
        sql += " ORDER BY name LIMIT %s"
        params.append(max(1, min(limit, 100)))
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


@app.post("/api/nutrition/plan")
def build_plan(payload: PlanRequestIn):
    """Автоподбор продуктов и граммов по выбранным категориям под норму ккал/день.

    Пользователь отмечает категории (белки, овощи, фрукты, сладости и т.д.)
    на неделю. Алгоритм сам подбирает конкретные продукты из этих категорий
    и их граммовку, чтобы суммарно закрыть дневную норму калорий и белков.
    Возвращает раскладку на 1 день и на неделю.
    """
    cats = [c.strip().lower() for c in (payload.categories or []) if c.strip()]
    if not cats:
        raise HTTPException(400, "Выбери хотя бы одну категорию продуктов")
    days = max(1, min(payload.days, 30))

    conn = get_db()
    try:
        # норма (последняя сохранённая)
        goal = conn.execute(
            "SELECT * FROM nutrition_goal ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if not goal:
            raise HTTPException(400, "Сначала рассчитай свою норму")
        target_kcal = goal["calories"]
        target_protein = goal["protein_g"]

        # продукты только из выбранных категорий
        placeholders = ",".join(["%s"] * len(cats))
        rows = conn.execute(
            f"""
            SELECT * FROM nutrition_products
            WHERE category IN ({placeholders})
            ORDER BY (protein_100 / (kcal_100 + 0.01)) DESC
            """,
            tuple(cats),
        ).fetchall()
    finally:
        conn.close()

    if not rows:
        raise HTTPException(404, "В выбранных категориях нет продуктов в справочнике")

    prods = [dict(r) for r in rows]

    # Двухфазный жадный подбор.
    # Фаза 1: закрываем норму белка нежирными белковыми продуктами.
    # Фаза 2: добиваем калории углеводами/жирами, НЕ превышая цель по белку.
    portions = []      # {product, grams}
    macro = {"kcal": 0.0, "protein": 0.0, "fat": 0.0, "carbs": 0.0}

    def add_portion(p, grams):
        if grams < 15:
            return
        portions.append({"product": p, "grams": round(grams, 1)})
        macro["kcal"] += p["kcal_100"] * grams / 100
        macro["protein"] += p["protein_100"] * grams / 100
        macro["fat"] += p["fat_100"] * grams / 100
        macro["carbs"] += p["carbs_100"] * grams / 100

    remaining_k = target_kcal
    remaining_p = target_protein
    protein_done = (target_protein <= 0)

    # Общий пул белковых продуктов
    protein_pool = sorted(
        [p for p in prods if p["protein_100"] >= 8],
        key=lambda p: -p["protein_100"]
    )

    # Фаза 0 — закрываем норму белка НЕБОЛЬШИМ числом разных белковых позиций.
    # Ключевое правило: НЕ превышать норму белка. Берём каждый вид белка ровно
    # столько, чтобы добрать до цели (no overshoot), и перестаём, как только цель достигнута.
    PROTEIN_OVER = 1.15  # допускаем превышение белка до 15% (норма 144 → до ~165)
    def _prot_base(name):
        s = name.split("(")[0].split(",")[0].strip().lower()
        words = s.split()
        # группируем по главному типу: все виды курицы, все виды творога и т.д.
        for key in ("куриная грудка", "куриное филе", "куриное бедро", "куриная голень",
                    "куриные крылышки", "куриная печень", "свинина", "сыр", "яйц", "творог", "рыб"):
            if key in s:
                return key
        return words[0] if words else s

    prot_used = 0
    prot_bases_used = set()
    for p in protein_pool:
        if remaining_p <= 0 or protein_done:
            break
        if prot_used >= 4:
            break
        pb = _prot_base(p["name"])
        if pb in prot_bases_used:
            continue  # этот вид белка уже есть — берём другой (грудка/сыр/яйца/рыба)
        # калорийность <= 200 ккал/100г — не основа белка (жир, сыр, масло)
        if p["kcal_100"] > 210 or p["protein_100"] < 10:
            continue
        # ровно под остаток белка (не перебираем)
        grams = min(remaining_p * 100.0 / p["protein_100"], 250.0)
        # не превысим ли общий белок норму больше, чем на PROTEIN_OVER?
        # (остаток уже учитывает цель, так что просто не даём порции раздуть свыше нормы)
        potential = macro["protein"] + p["protein_100"] * grams / 100
        if potential > target_protein * PROTEIN_OVER:
            grams = (target_protein * PROTEIN_OVER - macro["protein"]) * 100.0 / p["protein_100"]
        if grams < 30:
            continue  # слишком мелко — пропускаем
        add_portion(p, grams)
        prot_bases_used.add(pb)
        remaining_k -= p["kcal_100"] * grams / 100
        remaining_p -= p["protein_100"] * grams / 100
        prot_used += 1
        if remaining_p <= 0:
            protein_done = True
            break
    # белок считаем закрытым, если осталось набрать меньше 8% нормы
    protein_done = protein_done or remaining_p <= target_protein * 0.08

    # Фаза 2 — добрать остаток калорий НЕСКОЛЬКИМИ гарнирами (крупы/овощи/жиры).
    # Если белок уже закрыт, белковые продукты не трогаем вообще.
    # Чтобы набор был компактным: берём не больше GARNISH_SLOTS позиций-гарниров,
    # и не берём несколько почти одинаковых продуктов (одна каша/макароны).
    def _base_name(name):
        # основа имени: берём первое слово (или два — для «Макароны …») до запятой/скобки,
        # чтобы «Макароны отварные» и «Макароны из твёрдых» схлопнулись в один гарнир.
        s = name.split("(")[0].split(",")[0].strip().lower()
        words = s.split()
        if len(words) >= 2 and words[0] in ("макароны", "картофель", "каша", "рис", "овсянка", "творог", "сыр", "яйца", "орехи"):
            return words[0]
        # схлопываем все виды масла в одно базовое имя
        if "масл" in s:
            return "масло"
        return words[0] if words else s

    GARNISH_SLOTS = 4
    garnish_used = 0
    garnish_bases = set()
    if remaining_k > 0:
        def _carby_score(p):
            if protein_done and p["protein_100"] > 8:
                return -999
            return p["carbs_100"] * 0.5 + p["fat_100"] * 1.5 + p["protein_100"] * 0.1
        pool2 = sorted(prods, key=_carby_score, reverse=True)
        for p in pool2:
            if remaining_k <= 0:
                break
            if garnish_used >= GARNISH_SLOTS:
                break
            if protein_done and p["protein_100"] > 8:
                continue  # белок закрыт — лишний белок не добавляем
            bn = _base_name(p["name"])
            if bn in garnish_bases:
                continue  # уже есть похожий продукт (те же макароны/каша)
            density_k = p["kcal_100"] or 0.01
            g_allowed = min(remaining_k * 100.0 / density_k, 250.0)
            # чисто жировые (масло) — только маленькой порцией, не как гарнир
            if p["fat_100"] > 50:
                g_allowed = min(g_allowed, 30.0)
            grams = g_allowed
            if grams < 20:
                continue
            add_portion(p, grams)
            garnish_bases.add(bn)
            garnish_used += 1
            remaining_k -= p["kcal_100"] * grams / 100

    if not portions:
        raise HTTPException(500, "Не удалось подобрать рацион из выбранных категорий")

    # ---- «человеческие» единицы: как показать порцию пользователю ----
    # ключ: подстрока имени продукта (нижний регистр) → тип единицы.
    # grams — вес одной единицы; name_sing/name_plu — «шт» / «банка» / «стакан» и т.п.
    UNIT_RULES = [
        # (подстрока, вес 1 ед. в г, множ. назв., ед. множ., ед. ед.)
        ("яйцо", 55, "шт", "шт", "шт"),
        ("омлет", 150, "порц", "порции", "порция"),
        ("пашот", 55, "шт", "шт", "шт"),
        ("консерв", 185, "бан", "банки", "банка"),
        ("тунец", 185, "бан", "банки", "банка"),
        ("средняя", 150, "шт", "шт", "шт"),
        ("стакан", 250, "стак", "стакана", "стакан"),
        ("ломтик", 25, "шт", "шт", "шт"),
    ]
    # Простые правила на конец названия для формы именительного падежа
    def fmt_qty(grams, name):
        low = name.lower()
        for sub, unit_g, plu, plu_word, sing_word in UNIT_RULES:
            if sub in low and unit_g > 0:
                n = round(grams / unit_g)
                n = max(1, n)
                word = plu_word if n % 10 in (2, 3, 4) and not (10 < n % 100 < 15) else sing_word
                return {"qty": n, "unit": word, "grams": grams}
        return {"qty": None, "unit": None, "grams": round(grams, 1)}

    # ---- соответствие продукта картинке (static/foods/*.jpg) ----
    IMG_KEYWORDS = [
        ("яйц", "omelet-breakfast.jpg"), ("омлет", "omelet-breakfast.jpg"),
        ("творог", "cottage-cheese-snack.jpg"),
        ("овсян", "oatmeal-breakfast.jpg"),
        ("орех", "nuts-snack.jpg"), ("миндал", "nuts-snack.jpg"), ("грецк", "nuts-snack.jpg"),
        ("куриная грудка", "chicken-rice-lunch.jpg"), ("филе", "chicken-rice-lunch.jpg"),
        ("индейка", "chicken-rice-lunch.jpg"),
        ("говядин", "beef-rice-dinner.jpg"), ("стейк", "beef-rice-dinner.jpg"),
        ("лосос", "fish-potato-dinner.jpg"), ("семг", "fish-potato-dinner.jpg"),
        ("горбуш", "fish-veg.jpg"), ("форел", "fish-veg.jpg"), ("скумбр", "fish-veg.jpg"),
        ("тунец", "fish-veg.jpg"), ("треск", "fish-veg.jpg"), ("минтай", "fish-potato-dinner.jpg"),
        ("протеин", "protein-shake-snack.jpg"), ("чечевиц", "lentil-stew-lunch.jpg"),
    ]
    def img_for(name):
        low = name.lower()
        for sub, f in IMG_KEYWORDS:
            if sub in low:
                return "/static/foods/" + f
        return None

    day_plan = [
        {
            "name": it["product"]["name"],
            "category": it["product"]["category"],
            "grams": it["grams"],
            "qty": fmt_qty(it["grams"], it["product"]["name"]),
            "img": img_for(it["product"]["name"]),
            "kcal": round(it["product"]["kcal_100"] * it["grams"] / 100),
            "protein_g": round(it["product"]["protein_100"] * it["grams"] / 100, 1),
            "fat_g": round(it["product"]["fat_100"] * it["grams"] / 100, 1),
            "carbs_g": round(it["product"]["carbs_100"] * it["grams"] / 100, 1),
        }
        for it in portions
    ]

    return {
        "days": days,
        "categories": cats,
        "target_per_day": {"kcal": target_kcal, "protein_g": target_protein},
        "day": day_plan,
        "week": [
            {
                "name": it["product"]["name"],
                "category": it["product"]["category"],
                "grams_per_day": it["grams"],
                "grams_week": round(it["grams"] * days, 1),
                "kcal_per_day": round(it["product"]["kcal_100"] * it["grams"] / 100),
            }
            for it in portions
        ],
        "sum_day": {
            "kcal": round(macro["kcal"]),
            "protein_g": round(macro["protein"], 1),
            "fat_g": round(macro["fat"], 1),
            "carbs_g": round(macro["carbs"], 1),
        },
    }


@app.post("/api/nutrition/recipes")
def build_recipes(payload: PlanRequestIn):
    """Собрать готовые блюда из выбранных (галочками) категорий продуктов.

    Каждое блюдо строится вокруг белкового ядра + гарнира/овощей из выбранных
    категорий. Невыбранные продукты/специи (добавка, заправка) могут составлять
    не более 40% калорий блюда и помечаются флагом "extra".
    """
    cats = [c.strip().lower() for c in (payload.categories or []) if c.strip()]
    if not cats:
        raise HTTPException(400, "Выбери хотя бы одну категорию продуктов")

    conn = get_db()
    try:
        placeholders = ",".join(["%s"] * len(cats))
        rows = conn.execute(
            f"""
            SELECT * FROM nutrition_products
            WHERE category IN ({placeholders})
            ORDER BY name
            """,
            tuple(cats),
        ).fetchall()
        # все продукты, не входящие в выбор (для добавок ≤40%)
        all_rows = conn.execute("SELECT * FROM nutrition_products ORDER BY name").fetchall()
    finally:
        conn.close()

    if not rows:
        raise HTTPException(404, "В выбранных категориях нет продуктов в справочнике")

    chosen = [dict(r) for r in rows]
    # гарниры-завтраки (каши, молочка) и гарниры-обед/ужин (крупы, овощи)
    breakfast_bases = [p for p in chosen if p["category"] in {"молочка"} or
                       (p["category"] == "крупы" and any(k in p["name"].lower() for k in
                        ["овсян", "каш", "манн", "рис", "перлов", "пшен", "кукуруз"]))]
    lunch_bases = [p for p in chosen if p["category"] in {"овощи"} or
                   (p["category"] == "крупы" and p not in breakfast_bases)]
    # белковые ядра: для завтрака — завтрачные продукты (яйца, молочка, каши),
    # для обеда/ужина — мясо/рыба и другие белковые
    MEAT_CATS = {"мясо", "рыба"}
    breakfast_proteins = [p for p in chosen
                          if p["protein_100"] >= 8 and p["category"] in {"яйца", "молочка", "крупы"}]
    lunch_proteins = [p for p in chosen
                      if p["protein_100"] >= 12 and p["category"] in MEAT_CATS]
    # общий пул без дублей (для обеда/ужина ещё и белковые немясные, если мяса нет)
    all_proteins = [p for p in chosen if p["protein_100"] >= 12]
    # возможные добавки (специи, масло, соусы, орехи) — нейтральные по калорийности категории
    extras_all = [p for p in all_rows if p["category"] in {"соусы", "орехи", "сладости"}]

    def decl_non_masc(word):
        # упрощённая нормализация "Жареные" -> "жареным" для родительного падежа названия
        return word

    # склонение частых гарниров в творительный падеж (для «с …»); иначе — формат «+ …»
    INST_EYE = {
        "гречка отварная": "гречкой",
        "гречка": "гречкой",
        "овсянка на воде": "овсянкой на воде",
        "овсянка на молоке": "овсянкой на молоке",
        "овсянка": "овсянкой",
        "рис белый отварной": "рисом",
        "рис": "рисом",
        "булгур отварной": "булгуром",
        "горох отварной": "горохом",
        "горошек зелёный консерв.": "зелёным горошком",
        "макароны отварные": "макаронами",
        "макароны из твёрдых сортов": "макаронами из твёрдых сортов",
        "паста с томатным соусом": "пастой",
        "перловка отварная": "перловкой",
        "пшено отварное": "пшеном",
        "манная каша на молоке": "манной кашей",
        "каша кукурузная": "кукурузной кашей",
        "кукурузная каша": "кукурузной кашей",
        "ячневая каша": "ячневой кашей",
        "киноа отварное": "киноа",
        "чечевица отварная": "чечевицей",
        "фасоль красная отварная": "фасолью",
        "брокколи отварная": "брокколи",
        "вешенки жареные": "жареными вешенками",
        "шпинат свежий": "шпинатом",
        "цветная капуста отварная": "цветной капустой",
        "шампиньоны жареные": "жареными шампиньонами",
        "шампиньоны тушёные": "тушёными шампиньонами",
        "морковь тушёная": "тушёной морковью",
        "кабачки жареные": "жареными кабачками",
        "капуста тушёная": "тушёной капустой",
        "лук жареный": "жареным луком",
        "огурцы свежие": "свежими огурцами",
        "помидоры свежие": "свежими помидорами",
        "творог 5%": "творогом",
        "сыр адыгейский": "адыгейским сыром",
        "адыгейский сыр": "адыгейским сыром",
        "греческий йогурт": "греческим йогуртом",
        "йогурт натуральный 2%": "йогуртом",
        "сыр моцарелла": "моцареллой",
        "сыр пармезан": "пармезаном",
        "сыр сулугуни": "сулугуни",
        "сыр плавленый": "плавленым сыром",
        "сыр твёрдый (российский)": "твёрдым сыром",
        "куриное яйцо": "яйцом",
    }

    def recipe_title(prot, base):
        key = base["name"].lower().strip()
        inst = INST_EYE.get(key)
        pname = prot["name"]
        # гарнир не должен дублировать белок по названию
        p_key = prot["name"].lower()
        if p_key in key or key in p_key:
            return None
        if inst:
            return f"{pname} с {inst}"
        return f"{pname} + {base['name'].lower()}"

    result = []
    seen = set()

    def make_recipe(prot, base, meal):
        # не сочетать ингредиенты из одной категории (сыр с сыром, два сыра и т.п.)
        if prot["category"] == base["category"]:
            return None
        nonlocal_title = recipe_title(prot, base)
        if not nonlocal_title or nonlocal_title in seen:
            return None
        seen.add(nonlocal_title)
        prot_g, base_g = 140.0, 180.0
        kcal_cur = (prot["kcal_100"] * prot_g + base["kcal_100"] * base_g) / 100
        extra = None
        for e in extras_all:
            e_g = 8.0
            e_kcal = e["kcal_100"] * e_g / 100
            if e_kcal <= kcal_cur * 0.40:
                extra = {"name": e["name"], "grams": e_g, "kcal": round(e_kcal), "extra": True}
                kcal_cur += e_kcal
                break
        total_p = (prot["protein_100"] * prot_g + base["protein_100"] * base_g) / 100
        total_f = (prot["fat_100"] * prot_g + base["fat_100"] * base_g) / 100
        total_c = (prot["carbs_100"] * prot_g + base["carbs_100"] * base_g) / 100
        return {
            "name": nonlocal_title,
            "meal": meal,
            "ingredients": [
                {"name": prot["name"], "grams": prot_g,
                 "kcal": round(prot["kcal_100"] * prot_g / 100), "selected": True},
                {"name": base["name"], "grams": base_g,
                 "kcal": round(base["kcal_100"] * base_g / 100), "selected": True},
            ] + ([extra] if extra else []),
            "kcal": round(kcal_cur),
            "protein_g": round(total_p, 1),
            "fat_g": round(total_f, 1),
            "carbs_g": round(total_c, 1),
        }

    # собрать обеды/ужины (из мяса/рыбы + круп/овощей) и завтраки (завтрачные белки + каши/молочка)
    meals = []
    # завтраки: овсянка/каша/творог/йогурт/яйцо = протеин сам по себе, или каша+молочка
    used_bp = set()
    for prot in breakfast_proteins[:6]:
        used_bp.add(prot["id"])
        for base in breakfast_bases[:6]:
            if base["id"] == prot["id"]:
                continue
            rec = make_recipe(prot, base, "завтрак")
            if rec:
                meals.append(rec)
    # обеды/ужины: мясо/рыба
    used_lp = set()
    lp_pool = lunch_proteins[:8] if lunch_proteins else all_proteins[:8]
    for prot in lp_pool:
        used_lp.add(prot["id"])
        for base in lunch_bases[:6]:
            if base["id"] == prot["id"]:
                continue
            rec = make_recipe(prot, base, "обед/ужин")
            if rec:
                meals.append(rec)

    # итог: 1–2 завтрака + 2–3 обеда/ужина = 5 блюд
    breakfasts = [r for r in meals if r["meal"] == "завтрак"]
    lunches = [r for r in meals if r["meal"] == "обед/ужин"]
    breakfasts.sort(key=lambda r: -r["protein_g"])
    lunches.sort(key=lambda r: -r["protein_g"])

    final = []
    # завтраки: минимум 1, максимум 2
    n_breakfast = min(2, len(breakfasts)) if breakfasts else 0
    if n_breakfast == 0 and lunches:
        n_breakfast = 0
    # обеды/ужины: 2–3 (если есть место)
    n_lunch = min(3, len(lunches))
    if n_breakfast == 0:
        n_lunch = min(n_lunch, 3)
    # уложиться в ровно 5: если не хватает завтраков, добираем обедами и наоборот
    final = breakfasts[:n_breakfast] + lunches[:n_lunch]
    # добить до 5 из оставшихся, если какие-то категории пусты
    leftovers = [r for r in meals if r not in final]
    for r in leftovers:
        if len(final) >= 5:
            break
        final.append(r)

    return {"recipes": final[:5]}


@app.post("/api/nutrition/prices")
def nutrition_prices(payload: PlanRequestIn):
    """Цены в магазинах (Командор) по выбранным категориям продуктов.

    Пользователь отмечает галочками категории — система ищет их в каталоге
    магазинов Красноярска и показывает цену за 100 г белка с подписью магазина.
    """
    cats = payload.categories
    try:
        import price_compare as pc
    except Exception:
        raise HTTPException(500, "Модуль сбора цен недоступен")

    collected = pc.collect_for_protein(cats)
    store_id = collected.get("store_id")
    stores = pc.list_stores("Красноярск")
    store_name = "Командор (Красноярск)"
    for s in stores:
        if str(s["id"]) == str(store_id):
            store_name = f"{s['name']} — {s['address']}"
            break

    # дневная норма (последняя сохранённая цель) для метрики «% от нормы»
    target = {"protein_g": 144, "fat_g": 72, "carbs_g": 384}
    try:
        _conn = get_db()
        try:
            _g = _conn.execute(
                "SELECT protein_g, fat_g, carbs_g FROM nutrition_goal ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if _g:
                target = {k: (v or 0) for k, v in _g.items()}
        finally:
            _conn.close()
    except Exception:
        pass

    def _pct(val, norm):
        return round(val / norm * 100, 1) if (val is not None and norm) else None

    items_map = collected.get("items", {})
    result = []
    for cat, items in items_map.items():
        for it in items:
            # цена за 100 г белка убрана: для упаковочных товаров некорректна
            # (не съедаешь 900 г молока). Показываем белок во всей упаковке.
            result.append({
                "store_key": "komandor",
                "store_name": store_name,
                "category": cat,
                "title": it["name"],
                "price": it["price"],
                "price_per_kilo": it.get("price_per_kilo"),
                "protein_100": it.get("protein_100"),
                "fat_100": it.get("fat_100"),
                "carbs_100": it.get("carbs_100"),
                "protein_pack": it.get("protein_pack"),
                "fat_pack": it.get("fat_pack"),
                "carbs_pack": it.get("carbs_pack"),
                "pack_g": it.get("pack_g"),
                "is_weight": it.get("is_weight"),
                "pct_protein": _pct(it.get("protein_pack"), target["protein_g"]),
                "pct_fat": _pct(it.get("fat_pack"), target["fat_g"]),
                "pct_carbs": _pct(it.get("carbs_pack"), target["carbs_g"]),
                "photo": it["photo"],
                "link": it["link"],
            })

    # добавить позиции Магнита из БД (собираются через встроенный браузер)
    store_list = {s.get("id"): s for s in stores}
    magnit_rows = pc.collect_magnit_from_db(cats)
    for r in magnit_rows:
        result.append({
            "store_key": "magnit",
            "store_name": r.get("store_name") or "Магнит (Красноярск)",
            "category": r.get("product") or "другое",
            "title": r.get("title"),
            "price": r.get("price"),
            "price_per_kilo": r.get("price_per_kilo"),
            "protein_100": r.get("protein_100"),
            "fat_100": r.get("fat_100"),
            "carbs_100": r.get("carbs_100"),
            "protein_pack": r.get("protein_pack"),
            "fat_pack": r.get("fat_pack"),
            "carbs_pack": r.get("carbs_pack"),
            "pack_g": r.get("pack_g"),
            "is_weight": r.get("is_weight"),
            "pct_protein": _pct(r.get("protein_pack"), target["protein_g"]),
            "pct_fat": _pct(r.get("fat_pack"), target["fat_g"]),
            "pct_carbs": _pct(r.get("carbs_pack"), target["carbs_g"]),
            "photo": r.get("photo"),
            "link": r.get("link"),
        })

    # добавить позиции Красного Яра из БД (акции, собираются паресером krasyar.ru/akcii)
    krasyar_rows = pc.collect_krasyar_from_db(cats)
    for r in krasyar_rows:
        result.append({
            "store_key": "krasyar",
            "store_name": r.get("store_name") or "Красный Яр (Красноярск)",
            "category": r.get("product") or "другое",
            "title": r.get("title"),
            "price": r.get("price"),
            "price_per_kilo": r.get("price_per_kilo"),
            "protein_100": r.get("protein_100"),
            "fat_100": r.get("fat_100"),
            "carbs_100": r.get("carbs_100"),
            "protein_pack": r.get("protein_pack"),
            "fat_pack": r.get("fat_pack"),
            "carbs_pack": r.get("carbs_pack"),
            "pack_g": r.get("pack_g"),
            "is_weight": r.get("is_weight"),
            "pct_protein": _pct(r.get("protein_pack"), target["protein_g"]),
            "pct_fat": _pct(r.get("fat_pack"), target["fat_g"]),
            "pct_carbs": _pct(r.get("carbs_pack"), target["carbs_g"]),
            "photo": r.get("photo"),
            "link": r.get("link"),
        })

    return {"store_id": store_id, "store_name": store_name, "target": target, "collected_at": collected.get("collected_at"), "items": result}


class MagnitPricesIn(BaseModel):
    items: list = []
    store_name: str = "Магнит (пос. Солонцы, Красноярск)"


@app.post("/api/nutrition/prices/magnit")
def save_magnit_prices(payload: MagnitPricesIn):
    """Сохранить в БД позиции Магнита, собранные через встроенный браузер."""
    try:
        import price_compare as pc
    except Exception:
        raise HTTPException(500, "Модуль сбора цен недоступен")
    items = pc.enrich_magnit_protein(payload.items)
    cnt = pc.store_magnit_prices(items, store_name=payload.store_name)
    return {"saved": cnt, "store_name": payload.store_name}


class KrasyarPricesIn(BaseModel):
    items: list = []
    store_name: str = "Красный Яр (Красноярск)"


@app.post("/api/nutrition/prices/krasyar")
def save_krasyar_prices(payload: KrasyarPricesIn):
    """Сохранить в БД позиции Красного Яра (акции), собранные парсером krasyar.ru."""
    try:
        import price_compare as pc
    except Exception:
        raise HTTPException(500, "Модуль сбора цен недоступен")
    items = [pc.enrich_krasyar_item(it) for it in payload.items]
    cnt = pc.store_krasyar_prices(items, store_name=payload.store_name)
    return {"saved": cnt, "store_name": payload.store_name}



@app.post("/api/nutrition/prices/krasyar/collect")
def collect_krasyar_prices_endpoint():
    """Собрать акции Красного Яра на месте и сохранить в БД."""
    try:
        import price_compare as pc
    except Exception:
        raise HTTPException(500, "Модуль сбора цен недоступен")
    items = pc.collect_krasyar_akcii(max_pages=20)
    cnt = pc.store_krasyar_prices(items, store_name="Красный Яр (Красноярск)")
    return {"saved": cnt, "total": len(items), "store_name": "Красный Яр (Красноярск)"}


@app.post("/api/nutrition/entries")
def add_product_entry(payload: ProductEntryIn):
    """Добавить продукт в конкретный день с указанной граммовкой."""
    check_date(payload.date)
    if payload.grams <= 0 or payload.grams > 5000:
        raise HTTPException(400, "Граммовка должна быть от 1 до 5000 г")
    conn = get_db()
    try:
        prod = conn.execute(
            "SELECT * FROM nutrition_products WHERE id = %s", (payload.product_id,)
        ).fetchone()
        if not prod:
            raise HTTPException(404, "Продукт не найден")
        cur = conn.execute(
            """
            INSERT INTO nutrition_entries (date, product_id, grams, created_at)
            VALUES (%s, %s, %s, %s)
            RETURNING id
            """,
            (payload.date, payload.product_id, payload.grams,
             datetime.now().isoformat(timespec="seconds")),
        )
        conn.commit()
        entry_id = cur.fetchone()["id"]
    finally:
        conn.close()
    return {"id": entry_id, **dict(prod), "grams": payload.grams}


@app.get("/api/nutrition/entries/{date}")
def list_product_entries(date: str):
    """Продукты, добавленные в конкретный день, с пересчётом по граммовке."""
    check_date(date)
    conn = get_db()
    try:
        rows = conn.execute(
            """
            SELECT e.id, e.date, e.grams, e.created_at,
                   p.name, p.category, p.kcal_100, p.protein_100, p.fat_100, p.carbs_100
            FROM nutrition_entries e
            JOIN nutrition_products p ON p.id = e.product_id
            WHERE e.date = %s
            ORDER BY e.id
            """,
            (date,),
        ).fetchall()
        items = []
        for r in rows:
            factor = r["grams"] / 100.0
            items.append({
                "id": r["id"],
                "date": r["date"],
                "product_id": None,
                "name": r["name"],
                "category": r["category"],
                "grams": r["grams"],
                "kcal": round(r["kcal_100"] * factor),
                "protein_g": round(r["protein_100"] * factor, 1),
                "fat_g": round(r["fat_100"] * factor, 1),
                "carbs_g": round(r["carbs_100"] * factor, 1),
            })
    finally:
        conn.close()
    return items


@app.delete("/api/nutrition/entries/{entry_id}")
def delete_product_entry(entry_id: int):
    """Удалить запись продукта из дня."""
    conn = get_db()
    try:
        cur = conn.execute(
            "DELETE FROM nutrition_entries WHERE id = %s RETURNING id", (entry_id,)
        )
        conn.commit()
        deleted = cur.fetchone()
    finally:
        conn.close()
    if not deleted:
        raise HTTPException(404, "Запись не найдена")
    return {"deleted": entry_id}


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

        # Последний вес по каждому упражнению за предыдущий месяц (для переноса в начало графика):
        # к каждому name_key текущего месяца подбираем самую позднюю запись с весом в прошлом месяце.
        prev_year, prev_month = (year - 1, 12) if month == 1 else (year, month - 1)
        prev_prefix = f"{prev_year:04d}-{prev_month:02d}"
        prev_rows = conn.execute(
            """
            SELECT name_key, weight
            FROM exercises
            WHERE substr(date, 1, 7) = %s AND weight IS NOT NULL
            ORDER BY date, id
            """,
            (prev_prefix,),
        ).fetchall()
    finally:
        conn.close()

    prev_last = {}
    for r in prev_rows:
        prev_last[r["name_key"]] = r["weight"]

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
            "prev_weight": prev_last.get(key),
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
    {"key": "first_workout", "title": "Первая тренировка", "desc": "Первая тренировка за неделю", "icon": "🔥", "metric": "week_first", "goal": 1, "image": None},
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

        # Есть ли тренировка в текущей календарной неделе (Пн–Вс) — «первая тренировка недели»
        week_first = 0
        try:
            from datetime import date as _cdate, timedelta as _ctd
            today = _cdate.today()
            mon = today - _ctd(days=today.weekday())          # понедельник текущей недели
            sun = mon + _ctd(days=6)
            mon_s = mon.strftime("%Y-%m-%d")
            sun_s = sun.strftime("%Y-%m-%d")
            for ds in dates:
                if mon_s <= ds <= sun_s:
                    week_first = 1
                    break
        except Exception:
            week_first = 0

        # Максимум активных дней за календарную неделю (Пн–Вс)
        week_workouts = 0
        if dates:
            from datetime import date as _date, timedelta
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
            "week_first": week_first,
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


@app.get("/nutrition.html", include_in_schema=False)
def serve_nutrition():
    path = os.path.join(BASE_DIR, "nutrition.html")
    if not os.path.exists(path):
        raise HTTPException(
            500,
            f"Файл nutrition.html не найден рядом с main.py (ожидался: {path})"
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