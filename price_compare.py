"""Сравнение цен на белковые продукты в сетевых магазинах Красноярска.

Сейчас поддерживается «Командор» через открытый API «Копилки»
(kopilkago.ru). Источник отдаёт название, цену за кг, белок на 100 г и фото.
"""
import json
import re
import urllib.request
from datetime import datetime

KOPILKA_BASE = "https://kopilkago.ru"

# Магазин по умолчанию: Командор №357, Красноярск (ул. Норильская, 10А)
DEFAULT_STORE_ID = "472"

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/150.0 Safari/537.36"


def _get_json(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def list_stores(city: str = "Красноярск"):
    """Список магазинов в городе (Командор/Аллея/Хороший)."""
    data = _get_json(f"{KOPILKA_BASE}/api/stores?perPage=1000")
    arr = data if isinstance(data, list) else (data.get("results") or [])
    out = []
    for s in arr:
        c = (s.get("city") or {})
        if c.get("name", "").lower() == city.lower():
            out.append({
                "id": s.get("id"),
                "name": (s.get("name") or "").strip(),
                "address": s.get("address"),
                "format": s.get("formatName"),
                "lat": s.get("latitude"),
                "lng": s.get("longitude"),
            })
    return out


# категории «Копилки» для продуктов, сопоставленные с галочками UI
# ключ верхнего уровня = категория из интерфейса (мясо/рыба/яйца/молочка/крупы/...)
UI_CATEGORY_MAP = {
    "мясо": {"курица": 16, "говядина": 15, "свинина": 12},
    "рыба": {"рыба": 52, "рыбные_консервы": 136},
    "яйца": {"яйца": 75},
    "молочка": {"творог": 90, "молоко": 72, "сыр": 74},
    "крупы": {"крупы": 121},
    "овощи": {"овощи": 3},
    "фрукты": {"фрукты": 4},
    "орехи": {"орехи": 8},
    "выпечка": {"выпечка": 279},
    "соусы": {"соусы": 123},
    "сладости": {"сладости": 252},
    "напитки": {"напитки": 152},
}

# плоский словарь: категория API <-> id категории «Копилки»
CATEGORY_MAP = {}
for _ui_cats in UI_CATEGORY_MAP.values():
    CATEGORY_MAP.update(_ui_cats)


def _parse_weight(name: str):
    """Распознать вес/объём упаковки из названия. Возвращает вес в граммах или None."""
    s = (name or "").lower().replace("\xa0", " ").replace(",", ".")
    import re as _re
    # убираем проценты из рассмотрения, чтобы "1,5%" не мешало
    s_clean = _re.sub(r"\d+(?:\.\d+)?\s*%", "", s)
    # "1кг", "500г", "0.5кг", "1л", "250мл" — берём САМОЕ ПОСЛЕДНЕЕ осмысленное значение
    matches = list(_re.finditer(r"(\d+(?:\.\d+)?)\s*(кг|г|гр|л|мл)", s_clean))
    if matches:
        m = matches[-1]
        val, unit = m.group(1), m.group(2)
        val = float(val)
        # защита от мусора: 970мл -> 970, но не даём дикие значения (упаковка < 5 л)
        if unit == "кг":
            return val * 1000 if val < 5 else None
        if unit in ("г", "гр"):
            return val if 0 < val < 5000 else None
        if unit == "л":
            return val * 1000 if val < 5 else None
        if unit == "мл":
            return val if 0 < val < 5000 else None
    # яйца: "1уп 10шт", "10шт", "1уп 6шт"
    m2 = _re.search(r"(\d+)\s*шт", s)
    if m2 and ("яйц" in s):
        count = int(m2.group(1))
        # перепелиное яйцо ~10 г/шт, куриное ~55 г/шт (С1)
        per_egg = 10 if "перепел" in s else 55
        return count * per_egg
    return None


# Эталонное КБЖУ на 100 г для сырых овощей/фруктов/базовых продуктов,
# у которых API «Копилки» часто не отдаёт состав (по ключевым словам названия)
FALLBACK_MACRO = [
    # (подстрока, белок, жиры, углеводы) — на 100 г, типовые значения
    # Растительные напитки — перекрывают общие правила орехов/зерновых (длиннее совпадение)
    ("напиток растительный миндальн", 1.2, 2.4, 3.5),
    ("напиток миндальн", 1.2, 2.4, 3.5),
    ("миндальный напиток", 1.2, 2.4, 3.5),
    ("напиток соев", 3.0, 1.8, 2.5),
    ("напиток овсян", 1.0, 1.5, 7.0),
    ("напиток рисов", 0.3, 1.0, 10.0),
    ("растительный напиток", 1.0, 1.5, 5.0),
    ("картофел", 2, 0.4, 17),
    ("капуст", 1.8, 0.1, 5),
    ("морков", 1.3, 0.1, 7),
    ("лук", 1.4, 0.1, 10),
    ("томат", 1.1, 0.2, 4),
    ("помидор", 1.1, 0.2, 4),
    ("огурец", 0.8, 0.1, 2.8),
    ("огурц", 0.8, 0.1, 2.8),
    ("перец", 1.3, 0.1, 5),
    ("свекл", 1.5, 0.1, 9),
    ("кабачк", 0.6, 0.3, 5),
    ("баклажан", 1.2, 0.1, 6),
    ("тыкв", 1.0, 0.1, 7),
    ("гриб", 3.0, 0.5, 3),
    ("яблок", 0.4, 0.4, 10),
    ("груш", 0.4, 0.3, 11),
    ("банан", 1.5, 0.2, 21),
    ("апельсин", 0.9, 0.2, 8),
    ("мандарин", 0.8, 0.2, 8),
    ("киви", 1.1, 0.5, 9),
    ("хурм", 0.5, 0.3, 16),
    ("лимон", 0.9, 0.3, 5),
    ("виноград", 0.7, 0.2, 17),
    ("клубник", 0.8, 0.4, 7),
    ("малин", 1.2, 0.7, 12),
    ("черник", 0.7, 0.3, 14),
    ("смородин", 1.0, 0.4, 13),
    ("арбуз", 0.6, 0.1, 6),
    ("дын", 0.8, 0.3, 8),
    ("слив", 0.7, 0.3, 10),
    ("гранат", 1.6, 1.2, 14.0),
    ("питахай", 1.2, 0.4, 11.0),
    ("маракуй", 2.2, 0.7, 23.0),
    ("черешн", 1.1, 0.4, 11),
    ("орех", 15, 60, 15),
    ("кешью", 18, 44, 30),
    ("арахис", 25, 49, 16),
    ("фундук", 14, 61, 17),
    ("грецк", 15, 65, 14),
    ("семечк", 20, 51, 20),
    ("финик", 2, 0.5, 75),
    ("изюм", 3, 0.5, 79),
    ("кураг", 3, 0.5, 62),
    ("чернослив", 2, 0.4, 64),
    # яйца (куриное С1 ~12.6 г белка/11 жира; перепелиное ~12.6/11 и чуть выше белка)
    ("яйцо перепелин", 12.8, 11.5, 0.6),
    ("яйцо", 12.6, 11.0, 0.7),
    ("яйца", 12.6, 11.0, 0.7),
    # белок яичный / меланж
    ("белок яичн", 11.0, 0.2, 1.0),
    # недостающие овощи/фрукты/орехи (весовые и пакетированные)
    ("имбирь", 1.8, 0.8, 16.0),
    ("дайкон", 1.2, 0.1, 4.0),
    ("редис", 1.2, 0.1, 3.4),
    ("редьк", 1.2, 0.1, 6.0),
    ("чеснок", 6.5, 0.5, 30.0),
    ("брокол", 2.8, 0.4, 7.0),
    ("цветная капуста", 2.5, 0.3, 4.0),
    ("сельдерей", 0.9, 0.1, 3.0),
    ("шпинат", 2.9, 0.4, 3.6),
    ("салат", 1.4, 0.2, 2.0),
    ("грейпфрут", 0.8, 0.1, 8.7),
    ("ананас", 0.5, 0.2, 13.0),
    ("айва", 0.6, 0.1, 13.5),
    ("авокадо", 2.0, 15.0, 9.0),
    ("фейхоа", 1.0, 0.4, 11.0),
    ("свити", 0.7, 0.2, 9.0),
    ("помело", 0.8, 0.2, 8.6),
    ("фисташк", 20.0, 45.0, 27.0),
    ("миндал", 21.0, 49.0, 22.0),
    ("клюкв", 0.4, 0.1, 12.0),
    ("сушен*", 3.0, 1.0, 62.0),
    ("сушеный", 3.0, 1.0, 62.0),
    ("сушеная", 3.0, 1.0, 62.0),
    ("сушеное", 3.0, 1.0, 62.0),
    # соусы/напитки/сладости (базовые средние, если источник не отдаёт состав)
    ("кетчуп", 1.5, 0.2, 16.0),
    ("горчиц", 5.0, 6.0, 12.0),
    ("майонез", 2.0, 45.0, 5.0),
    ("соус", 2.0, 15.0, 10.0),
    ("ткемал", 1.0, 1.0, 10.0),
    ("хрен", 2.0, 3.0, 10.0),
    ("квас", 0.2, 0.0, 5.0),
    ("кисель", 0.0, 0.0, 13.0),
    ("лимонад", 0.0, 0.0, 8.0),
    ("газирован", 0.0, 0.0, 7.0),
    ("напиток газир", 0.0, 0.0, 9.0),
    ("сок", 0.5, 0.1, 9.0),
    ("какао", 4.0, 8.0, 40.0),
    ("чай", 0.1, 0.0, 0.2),
    ("кофе", 0.2, 0.0, 0.0),
    ("карамел", 1.0, 2.0, 95.0),
    ("кекс", 6.0, 22.0, 50.0),
    ("шоколад", 5.0, 32.0, 55.0),
    ("печенье", 7.0, 20.0, 68.0),
    ("конфет", 3.0, 20.0, 70.0),
    ("бараночн", 10.0, 3.0, 75.0),
    # выпечка
    ("булочк", 8.0, 9.0, 55.0),
    ("баранк", 10.0, 3.0, 70.0),
    ("багет", 8.0, 2.0, 55.0),
    ("хлебц", 10.0, 5.0, 60.0),
    ("лаваш", 9.0, 3.0, 50.0),
    ("батон", 8.0, 3.0, 50.0),
    ("сдоба", 8.0, 10.0, 55.0),
    ("сушк", 10.0, 3.0, 70.0),
    ("соломк", 8.0, 5.0, 60.0),
    ("хлеб", 8.0, 2.0, 45.0),
    ("плюшк", 8.0, 10.0, 55.0),
    ("кекс командор", 6.0, 22.0, 50.0),
    ("пирожн", 6.0, 22.0, 50.0),
    ("гречн", 12.5, 3.3, 62.0),
    ("мармелад", 0.6, 0.1, 76.0),
    ("компотн", 0.5, 0.1, 14.0),
    # соусы/масла
    ("аджик", 1.5, 2.0, 8.0),
    ("масло оливк", 0.0, 99.9, 0.0),
    ("масло кокосов", 0.0, 99.0, 0.0),
    ("масло кукурузн", 0.0, 99.9, 0.0),
    ("масло подсолн", 0.0, 99.9, 0.0),
    ("масло ", 0.0, 99.0, 0.0),
    # сладости
    ("маршмеллоу", 1.5, 0.2, 80.0),
    ("зефир", 0.8, 0.1, 79.0),
    ("желе", 3.0, 0.0, 18.0),
    ("жевательн", 0.0, 0.3, 70.0),
    ("резинк", 0.0, 0.3, 70.0),
    # напитки
    ("тоник", 0.0, 0.0, 7.0),
    ("вода ", 0.0, 0.0, 0.0),
    ("вода питьев", 0.0, 0.0, 0.0),
]


def fetch_category_products(cat_id: int, store_id: str = DEFAULT_STORE_ID, per_page: int = 50):
    """Товары категории в выбранном магазине с ценами."""
    url = f"{KOPILKA_BASE}/api/categories/{cat_id}/products?storeId={store_id}&page=1&perPage={per_page}"
    data = _get_json(url)
    results = data.get("results") or []
    out = []
    for it in results:
        p = it.get("productId") or {}
        props = p.get("properties") or {}
        _title_for_fallback = (p.get("name") or "").lower()
        try:
            protein = float(props.get("proteins")) if props.get("proteins") else None
        except (TypeError, ValueError):
            protein = None
        try:
            fat = float(props.get("fats")) if props.get("fats") else None
        except (TypeError, ValueError):
            fat = None
        try:
            carbs = float(props.get("carbohydrates")) if props.get("carbohydrates") else None
        except (TypeError, ValueError):
            carbs = None
        # если КБЖУ из API нет — подставляем эталон по ключевым словам названия
        if protein is None or fat is None or carbs is None:
            fb = None
            # растительные напитки: если в названии есть «напиток» + орех/зерно/соя
            # — используем значения напитка, а не ореха
            if "напиток" in _title_for_fallback:
                drink_keys = [
                    ("миндальн", 1.2, 2.4, 3.5), ("миндальное", 1.2, 2.4, 3.5),
                    ("соев", 3.0, 1.8, 2.5), ("овсян", 1.0, 1.5, 7.0),
                    ("рисов", 0.3, 1.0, 10.0), ("кокосов", 0.2, 1.8, 2.5),
                    ("гречнев", 1.0, 1.5, 6.0), ("кедров", 1.5, 5.0, 3.0),
                ]
                for dk, dp, df, dc in drink_keys:
                    if dk in _title_for_fallback:
                        fb = (dk, dp, df, dc)
                        break
            if fb is None:
                for sub, pl, fl, cl in FALLBACK_MACRO:
                    if sub in _title_for_fallback:
                        if fb is None or len(sub) > len(fb[0]):
                            fb = (sub, pl, fl, cl)
            # запасной словарь для белковых продуктов (мясо/рыба/молочка/крупы/яйца),
            # которые часто есть в API, а у весовых позиций (ЮхановМит и т.п.) — нет
            if fb is None:
                for sub, pl, fl, cl in MAGNIT_MACRO_REF:
                    if sub in _title_for_fallback:
                        if fb is None or len(sub) > len(fb[0]):
                            fb = (sub, pl, fl, cl)
            if fb:
                _, pl, fl, cl = fb
                protein = protein if protein is not None else pl
                fat = fat if fat is not None else fl
                carbs = carbs if carbs is not None else cl
        price_kilo = it.get("regularPricePerKilo") or it.get("discountPricePerKilo")
        price = it.get("regularPrice") or it.get("discountPrice")
        photos = p.get("photos") or []

        # распознаём вес/объём упаковки из названия (450г, 0,93л, 10шт и т.д.)
        pack_g = _parse_weight(p.get("name") or "")

        # если цена за кг неизвестна, а товар упакован — пересчитаем из веса упаковки
        if not price_kilo and price:
            try:
                pv = float(price)
            except (TypeError, ValueError):
                pv = None
            if pack_g and pv:
                price_kilo = pv / pack_g * 1000

        is_weight = pack_g is None
        # весовой товар без фикс. веса (фрукты, овощи, мясо «вес») — берём типичную порцию 500 г
        if is_weight and price_kilo:
            pack_g = 500
            if not price:
                price = round(price_kilo * pack_g / 1000, 2)

        # макросы в упаковке (г): на 100 г × вес упаковки в г / 100
        def _pack(per100):
            if per100 and pack_g:
                return round(per100 * pack_g / 100, 1)
            return None

        protein_pack = _pack(protein)
        fat_pack = _pack(fat)
        carbs_pack = _pack(carbs)

        out.append({
            "name": (p.get("name") or "").strip(),
            "price": float(price) if price is not None else None,        # цена за упаковку/указанную ед.
            "price_per_kilo": float(price_kilo) if price_kilo is not None else None,
            "protein_100": protein,
            "fat_100": fat,
            "carbs_100": carbs,
            "protein_pack": protein_pack,       # белок во всей упаковке, г
            "fat_pack": fat_pack,               # жиры во всей упаковке, г
            "carbs_pack": carbs_pack,           # углеводы во всей упаковке, г
            "pack_g": pack_g,                   # вес/объём упаковки, г (или мл ~ г)
            "is_weight": is_weight,             # весовой товар без фикс. порции
            "photo": photos[0] if photos else None,
            "measure": None,
            "link": None,
        })
    return out


def collect_for_protein(cats: list, store_id: str = DEFAULT_STORE_ID) -> dict:
    """Для каждой выбранной категории собрать подходящие позиции из «Копилки».

    cats — список значений галочек интерфейса: ['мясо','рыба','яйца'...].
    Если список пуст — собираем все категории.
    """
    result = {}
    seen_cat = set()
    if not cats:
        ui_cats = list(UI_CATEGORY_MAP.keys())
    else:
        ui_cats = [c for c in cats if c in UI_CATEGORY_MAP]
    for ui_cat in ui_cats:
        for key, cat_id in UI_CATEGORY_MAP[ui_cat].items():
            if cat_id in seen_cat:
                continue
            seen_cat.add(cat_id)
            items = fetch_category_products(cat_id, store_id=store_id)
            if not items:
                continue
            result.setdefault(ui_cat, []).extend(items)
    return {"store_id": store_id, "collected_at": datetime.now().isoformat(timespec="seconds"), "items": result}


# --- Магнит: берём данные из БД (store_key='magnit'), собираются через встроенный браузер ---
def collect_magnit_from_db(categories: list):
    """Прочитать сохранённые позиции Магнита из таблицы nutrition_prices."""
    import psycopg
    import os
    url = os.environ.get("DATABASE_URL")
    if not url:
        return []
    try:
        conn = psycopg.connect(url)
        conn.row_factory = psycopg.rows.dict_row
        try:
            if categories:
                ph = ",".join(["%s"] * len(categories))
                rows = conn.execute(
                    f"SELECT * FROM nutrition_prices WHERE store_key='magnit' AND product IN ({ph})",
                    tuple(categories),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM nutrition_prices WHERE store_key='magnit'"
                ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()
    except Exception:
        return []


def store_magnit_prices(items, store_name="Магнит (пос. Солонцы, Красноярск)"):
    """Сохранить собранные позиции Магнита в nutrition_prices (store_key='magnit')."""
    import psycopg
    import os
    url = os.environ.get("DATABASE_URL")
    if not url:
        return 0
    collected_at = datetime.now().isoformat(timespec="seconds")
    conn = psycopg.connect(url)
    try:
        cur = conn.cursor()
        # удалим прошлые позиции Магнита и вставим свежие
        cur.execute("DELETE FROM nutrition_prices WHERE store_key='magnit'")
        cnt = 0
        for it in items:
            cur.execute(
                """INSERT INTO nutrition_prices
                   (store_key, store_name, product, title, price, price_per_kilo,
                    protein_100, fat_100, carbs_100, price_per_100g_protein,
                    protein_pack, fat_pack, carbs_pack, pack_g, is_weight, photo, link, collected_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    "magnit", store_name, it.get("category", ""), it.get("title", ""),
                    it.get("price"), it.get("price_per_kilo"),
                    it.get("protein_100"), it.get("fat_100"), it.get("carbs_100"),
                    it.get("price_per_100g_protein"),
                    it.get("protein_pack"), it.get("fat_pack"), it.get("carbs_pack"),
                    it.get("pack_g"), it.get("is_weight"),
                    it.get("photo"), it.get("link"), collected_at,
                ),
            )
            cnt += 1
        conn.commit()
        return cnt
    finally:
        conn.close()


# Эталонное КБЖУ на 100 г по ключевым словам для товаров Магнита (примерно, типовые значения)
MAGNIT_MACRO_REF = [
    # (подстрока, белок, жиры, углеводы)
    ("грудка", 29.0, 5.6, 0.0),
    ("филе грудки куриц", 23.0, 4.0, 0.5),
    ("филе куриц", 23.0, 4.0, 0.5),
    ("фарш", 18.0, 15.0, 0.5),
    ("печень говяжь", 22.0, 3.0, 0.0),
    ("говяж", 20.0, 8.0, 0.0),
    ("говядин", 20.0, 8.0, 0.0),
    ("свинин", 18.0, 22.0, 0.0),
    ("свин", 18.0, 22.0, 0.0),
    ("индейк", 19.0, 5.0, 0.0),
    ("бройлер", 18.0, 9.0, 0.0),
    ("цыпленок", 18.0, 9.0, 0.0),
    ("котлет", 14.0, 12.0, 8.0),
    ("шашлык", 16.0, 15.0, 2.0),
    ("антрекот", 18.0, 15.0, 0.0),
    ("шея", 18.0, 22.0, 0.0),
    ("ребр", 17.0, 18.0, 0.0),
    ("грудинк", 17.0, 20.0, 0.0),
    ("бедро", 18.0, 12.0, 0.0),
    ("вырезк", 20.0, 6.0, 0.0),
    ("лытки", 18.0, 15.0, 0.0),
    ("окорок", 17.0, 20.0, 0.0),
    ("лопатк", 17.0, 20.0, 0.0),
    ("карбонад", 22.0, 15.0, 0.0),
    ("яйцо", 12.6, 11.0, 0.7),
    ("яйца", 12.6, 11.0, 0.7),
    ("творог", 17.0, 5.0, 3.0),
    ("молоко", 3.0, 2.5, 4.7),
    ("сыр", 24.0, 29.0, 0.0),
    ("брынз", 17.0, 18.0, 0.5),
    ("творожн", 12.0, 4.0, 12.0),
    ("десерт", 5.0, 6.0, 20.0),
    ("пудинг", 3.0, 4.0, 18.0),
    ("суфле", 5.0, 7.0, 20.0),
    ("напиток молочн", 3.0, 2.5, 5.0),
    ("палочки творожн", 11.0, 18.0, 20.0),
    ("продукт творожн", 10.0, 6.0, 16.0),
    ("кефир", 3.0, 2.5, 4.0),
    ("сметан", 3.0, 15.0, 3.0),
    ("кускус", 12.8, 0.6, 77.4),
    ("булгур", 12.3, 1.3, 75.9),
    ("полба", 14.7, 2.4, 66.4),
    ("перлов", 9.3, 1.1, 73.7),
    ("ячнев", 10.0, 1.3, 71.4),
    ("чечевиц", 24.0, 1.5, 46.0),
    ("пшен", 11.0, 3.0, 69.0),
    ("манн", 10.3, 1.0, 70.6),
    ("кукурузн круп", 8.3, 1.2, 75.0),
    ("гречк", 12.5, 3.3, 62.0),
    ("гречнев", 12.5, 3.3, 62.0),
    ("рис", 7.0, 0.6, 78.0),
    ("овсян", 13.0, 6.0, 68.0),
    ("геркулес", 13.0, 6.0, 68.0),
    ("лосось", 22.0, 13.0, 0.0),
    ("сёмга", 22.0, 13.0, 0.0),
    ("форель", 20.0, 12.0, 0.0),
    ("форел", 20.0, 12.0, 0.0),
    ("скумбри", 18.0, 14.0, 0.0),
    ("сельд", 17.0, 16.0, 0.0),
    ("тунец", 22.0, 1.0, 0.0),
    ("путассу", 17.0, 1.5, 0.0),
    ("кильк", 17.0, 7.0, 0.0),
    ("шпрот", 17.0, 17.0, 0.0),
    ("салак", 18.0, 7.0, 0.0),
    ("краба", 18.0, 1.0, 0.0),
    ("кальмар", 18.0, 2.0, 0.0),
    ("креветк", 18.0, 1.0, 0.0),
    ("мидии", 16.0, 2.0, 2.0),
    ("осьминог", 18.0, 1.5, 0.0),
    ("икра", 30.0, 12.0, 1.0),
    ("тушенк", 17.0, 15.0, 0.5),
    ("крем-паста", 17.0, 18.0, 3.0),
    ("паштет", 15.0, 20.0, 3.0),
    ("анчоус", 20.0, 12.0, 1.0),
    ("сардин", 19.0, 13.0, 0.0),
    ("мойв", 16.0, 11.0, 0.0),
    ("горбуш", 20.0, 5.0, 0.0),
    ("окун", 18.0, 3.0, 0.0),
    ("треск", 17.0, 0.6, 0.0),
    ("судак", 19.0, 1.0, 0.0),
    ("камбала", 16.0, 3.0, 0.0),
    ("палтус", 18.0, 3.0, 0.0),
    ("щук", 18.0, 2.0, 0.0),
    ("ставрид", 19.0, 5.0, 0.0),
    ("скумбр", 18.0, 14.0, 0.0),
    ("минта", 16.0, 1.0, 0.0),
    ("хамс", 20.0, 10.0, 0.0),
]


def enrich_magnit_protein(items):
    """Добавить белки/жиры/углеводы на 100 г позициям Магнита по эталону ключевых слов."""
    for it in items:
        if it.get("protein_100") is not None:
            continue
        low = (it.get("title") or "").lower()
        match = None
        for sub, prot, fat, carbs in MAGNIT_MACRO_REF:
            if sub in low:
                if match is None or len(sub) > len(match[0]):
                    match = (sub, prot, fat, carbs)
        if not match:
            continue
        _, prot, fat, carbs = match
        it["protein_100"] = prot
        it["fat_100"] = fat
        it["carbs_100"] = carbs
        pack_g = _parse_weight(it.get("title") or "")
        if pack_g:
            it["pack_g"] = pack_g
            it["protein_pack"] = round(prot * pack_g / 100, 1)
            it["fat_pack"] = round(fat * pack_g / 100, 1)
            it["carbs_pack"] = round(carbs * pack_g / 100, 1)
    return items


# ---------------------------------------------------------------------------
# Красный Яр — акции (krasyar.ru/akcii). Источник — SSR-страницы Bitrix,
# доступные по прямой ссылке без капчи. Пагинация: ?PAGEN_1=N.
# У карточки есть название, текущая и старая цена (в рублях, из JS-блока
# JCCatalogItem или price/old_price), фото и скидка.
# ---------------------------------------------------------------------------
KRASYAR_BASE = "https://www.krasyar.ru"
KRASYAR_AKCII = "/akcii/"

# Эталонное КБЖУ на 100 г по ключевым словам для акций Красного Яра
KRASYAR_MACRO_REF = [
    # (подстрока, белок, жиры, углеводы)
    ("грудка куриц", 23.0, 4.0, 0.5),
    ("бедро кури", 18.0, 10.0, 0.0),
    ("филе куриц", 23.0, 4.0, 0.5),
    ("куриц", 18.0, 9.0, 0.0),
    ("говяд", 20.0, 8.0, 0.0),
    ("свинин", 18.0, 22.0, 0.0),
    ("индейк", 19.0, 5.0, 0.0),
    ("фарш", 18.0, 15.0, 0.5),
    ("сосис", 12.0, 22.0, 2.0),
    ("колбас", 13.0, 24.0, 0.0),
    ("ветчин", 18.0, 8.0, 1.0),
    ("печен", 17.0, 6.0, 3.0),
    ("плов", 7.0, 9.0, 27.0),
    ("форел", 20.0, 12.0, 0.0),
    ("лосос", 22.0, 13.0, 0.0),
    ("семг", 22.0, 13.0, 0.0),
    ("скумбри", 18.0, 14.0, 0.0),
    ("сельд", 17.0, 16.0, 0.0),
    ("тунец", 22.0, 1.0, 0.0),
    ("минта", 16.0, 1.0, 0.0),
    ("икра", 30.0, 12.0, 1.0),
    ("кальмар", 18.0, 2.0, 0.0),
    ("креветк", 18.0, 1.0, 0.0),
    ("яйцо", 12.6, 11.0, 0.7),
    ("яйца", 12.6, 11.0, 0.7),
    ("творог", 17.0, 5.0, 3.0),
    ("творожн", 12.0, 3.0, 14.0),
    ("молок", 3.0, 2.5, 4.7),
    ("сыр", 24.0, 29.0, 0.0),
    ("кефир", 3.0, 2.5, 4.0),
    ("сметан", 3.0, 15.0, 3.0),
    ("сливк", 2.5, 20.0, 4.0),
    ("йогурт", 3.5, 2.5, 12.0),
    ("йогуртн", 3.5, 2.5, 12.0),
    ("масло", 1.0, 72.0, 1.0),
    ("ряженк", 3.0, 4.0, 5.0),
    ("простокваш", 3.0, 2.5, 4.0),
    ("гречк", 12.5, 3.3, 62.0),
    ("рис", 7.0, 0.6, 78.0),
    ("овсян", 13.0, 6.0, 68.0),
    ("геркулес", 13.0, 6.0, 68.0),
    ("хлопья", 7.0, 3.0, 80.0),
    ("макарон", 11.0, 1.5, 71.0),
    ("спагетти", 11.0, 1.5, 71.0),
    ("пенне", 11.0, 1.5, 71.0),
    ("лазанья", 11.0, 1.5, 71.0),
    ("горох", 20.0, 2.0, 53.0),
    ("чечевиц", 24.0, 1.5, 46.0),
    ("фасол", 21.0, 2.0, 47.0),
    ("нут", 19.0, 6.0, 61.0),
    ("мука", 10.0, 1.5, 70.0),
]

# Категории UI по ключевым словам названия (совпадают с галочками)
KRASYAR_CATEGORY_REF = [
    # (категория, regex-паттерн)
    ("мясо", r"(?<!печенье )(грудк|филе|фарш |фарш $|куриц|говяд|свин(?!.)|индейк|бройлер|печень |сосис|колбас|ветчин|окорок|карбонад|мяс|бедро|шейк|стейк|плов|гуляш|шейка|лангет|шницел|бифштекс|тушка|цыпленк)"),
    ("рыба", r"форел|лосос|семг|скумбри|сельд|тунец|минта|горбуш|треск|оку |мойв|ставрид|кальмар|креветк|судак|камбала|палтус|щук|икра "),
    ("яйца", r"яйц"),
    ("молочка", r"молок|творог|сыр|кефир|сметан|сливк|йогурт|масл(?!о расти)|ряженк|простоква|биойогурт|десерт в стакане|творожн"),
    ("крупы", r"гречк|рис|овсян|геркулес|круп|макарон|спагетти|пшен|горох|чечевиц|фасол|нут|мука|хлопья|каша|лазанья|булгур|кускус|мюсли"),
    ("овощи", r"картофел|морков|лук |капуст|томат|свекл|огурец|перец|кабачк|баклажан|тыкв|редис|помидор|брокол|оливк|маслин"),
    ("фрукты", r"яблок|груш|банан|апельсин|мандарин|киви|хурм|лимон|виноград|слив|арбуз|дын|гранат|клубник|малин|черник|сморо|персик|абрикос|нектар|пит|ананас|авокадо|цитрус"),
    ("орехи", r"орех|кешью|арахис|фундук|грецк|семечк|миндал|фисташк"),
    ("выпечка", r"хлеб|батон|булочк|пирожн|торт|кекс|печенье|вафл|пряник|пирог|круассан|лаваш|лепешк|печ.мюсли|пеню"),
    ("соусы", r"соус|кетчуп|майонез|горчиц|заправк"),
    ("сладости", r"конфет|шоколад|карамел|зефир|мармелад|халв|грильяж|кондитер|печенье сдобн"),
    ("напитки", r"чай|кофе|сок|компот|квас|лимонад|вода |морс|какао|напитк"),
]


def _parse_krasyar_card(block: str):
    """Извлечь данные из одного блока карточки акции Красного Яра."""
    t = re.search(r'class="name">(.*?)</div>', block, re.S)
    if not t:
        return None
    name = re.sub(r"\s+", " ", t.group(1)).strip()
    if not name:
        return None
    price = re.search(r"'PRICE':'([\d.]+)'", block) or re.search(r"'BASE_PRICE':'([\d.]+)'", block)
    old = re.search(r'old_price product-item-price-old">\s*<span>([\d,]+)</span>', block)
    disc = re.search(r'product-item-label-ring[^>]*>\s*<span>([^<]+)</span>', block)
    img = re.search(r'product_item_img-bg" src="([^"]+)"', block)
    href = re.search(r'data-href="([^"]+)"', block)
    return {
        "title": name,
        "price": float(price.group(1)) if price else None,
        "old_price": float(old.group(1).replace(",", ".")) if old else None,
        "discount": disc.group(1) if disc else None,
        "photo": KRASYAR_BASE + img.group(1) if img else None,
        "link": KRASYAR_BASE + href.group(1) if href else None,
    }


def fetch_krasyar_akcii(max_pages: int = 20):
    """Собрать все товары раздела акций Красного Яра (постранично).

    Источник отдаёт SSR-HTML без капчи; пагинация через ?PAGEN_1=N.
    Останавливаемся, когда страница пустая или повторился первый товар.
    """
    import re as _re
    items = []
    seen_names = set()
    first_name = None
    for p in range(1, max_pages + 1):
        url = f"{KRASYAR_BASE}{KRASYAR_AKCII}?PAGEN_1={p}"
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        try:
            html = urllib.request.urlopen(req, timeout=25).read().decode("utf-8", "ignore")
        except Exception:
            break
        cards = html.split('<div class="product_item product-item">')[1:]
        if not cards:
            break
        added = 0
        for blk in cards:
            item = _parse_krasyar_card(blk)
            if not item or not item["title"]:
                continue
            if item["title"] in seen_names:
                continue
            # если это первая страница — запоминаем имя для стоп-условия
            if p == 1 and first_name is None:
                first_name = item["title"]
            if p > 1 and item["title"] == first_name:
                return items
            seen_names.add(item["title"])
            items.append(item)
            added += 1
        if not added:
            break
    return items


def classify_krasyar_item(item: dict) -> str:
    """Определить категорию UI по названию товара (или 'другое')."""
    low = (item.get("title") or "").lower()
    for cat, pat in KRASYAR_CATEGORY_REF:
        if re.search(pat, low):
            return cat
    return "другое"


def enrich_krasyar_item(item: dict):
    """Добавить вес, категорию и КБЖУ-эталон позиции акции Красного Яра."""
    item["category"] = classify_krasyar_item(item)
    pack_g = _parse_weight(item.get("title") or "")
    # весовой товар (без веса в названии) — считаем за 1 кг
    is_weight = pack_g is None
    if is_weight:
        pack_g = 1000
    item["pack_g"] = pack_g
    item["is_weight"] = is_weight
    low = (item.get("title") or "").lower()
    match = None
    # Приоритетные подстроки: более специфичный продукт побеждает общий.
    # Например «творог простояквашино» — творог, а не простоякваша.
    priority = [
        ("филе грудки куриц", 23.0, 4.0, 0.5),
        ("грудка куриц", 23.0, 4.0, 0.5),
        ("бедро кури", 18.0, 10.0, 0.0),
        ("творог", 17.0, 5.0, 3.0),
        ("сыр", 24.0, 29.0, 0.0),
        ("макарон", 11.0, 1.5, 71.0),
        ("спагетти", 11.0, 1.5, 71.0),
("гречк", 12.5, 3.3, 62.0),
    ("гречнев", 12.5, 3.3, 62.0),
        ("рис", 7.0, 0.6, 78.0),
        ("хлопья", 7.0, 3.0, 80.0),
        ("йогурт", 3.5, 2.5, 12.0),
        ("йогуртн", 3.5, 2.5, 12.0),
        ("сметан", 3.0, 15.0, 3.0),
        ("кефир", 3.0, 2.5, 4.0),
        ("сливк", 2.5, 20.0, 4.0),
        ("молок", 3.0, 2.5, 4.7),
        ("простокваш", 3.0, 2.5, 4.0),
        ("ряженк", 3.0, 4.0, 5.0),
        ("фарш", 18.0, 15.0, 0.5),
        ("сосис", 12.0, 22.0, 2.0),
        ("колбас", 13.0, 24.0, 0.0),
        ("ветчин", 18.0, 8.0, 1.0),
        ("печень", 17.0, 6.0, 3.0),
        ("плов", 7.0, 9.0, 27.0),
        ("куриц", 18.0, 9.0, 0.0),
        ("говяд", 20.0, 8.0, 0.0),
        ("свинин", 18.0, 22.0, 0.0),
        ("индейк", 19.0, 5.0, 0.0),
        ("форел", 20.0, 12.0, 0.0),
        ("лосос", 22.0, 13.0, 0.0),
        ("семг", 22.0, 13.0, 0.0),
        ("скумбри", 18.0, 14.0, 0.0),
        ("сельд", 17.0, 16.0, 0.0),
        ("тунец", 22.0, 1.0, 0.0),
        ("минта", 16.0, 1.0, 0.0),
        ("икра", 30.0, 12.0, 1.0),
        ("яйцо", 12.6, 11.0, 0.7),
        ("яйца", 12.6, 11.0, 0.7),
        ("овсян", 13.0, 6.0, 68.0),
        ("геркулес", 13.0, 6.0, 68.0),
        ("горох", 20.0, 2.0, 53.0),
        ("чечевиц", 24.0, 1.5, 46.0),
        ("фасол", 21.0, 2.0, 47.0),
        ("нут", 19.0, 6.0, 61.0),
        ("мука", 10.0, 1.5, 70.0),
    ]
    for sub, prot, fat, carbs in priority:
        if sub in low:
            match = (sub, prot, fat, carbs)
            break
    if not match:
        for sub, prot, fat, carbs in KRASYAR_MACRO_REF + FALLBACK_MACRO + MAGNIT_MACRO_REF:
            if sub in low and sub != " ":
                if match is None or len(sub) > len(match[0]):
                    match = (sub, prot, fat, carbs)
    if match:
        _, prot, fat, carbs = match
        item["protein_100"] = prot
        item["fat_100"] = fat
        item["carbs_100"] = carbs
    else:
        item["protein_100"] = item.get("protein_100")
        item["fat_100"] = item.get("fat_100")
        item["carbs_100"] = item.get("carbs_100")
    # цена за 1 кг
    if item.get("price") is not None and pack_g:
        item["price_per_kilo"] = round(item["price"] / pack_g * 1000, 2)
    else:
        item["price_per_kilo"] = None
    if item.get("protein_100") is not None and pack_g:
        item["protein_pack"] = round(item["protein_100"] * pack_g / 100, 1)
        item["fat_pack"] = round((item.get("fat_100") or 0) * pack_g / 100, 1)
        item["carbs_pack"] = round((item.get("carbs_100") or 0) * pack_g / 100, 1)
    else:
        item["protein_pack"] = None
        item["fat_pack"] = None
        item["carbs_pack"] = None
    return item


def collect_krasyar_akcii(max_pages: int = 20):
    """Собрать акции Красного Яра, обогатить эталонами, вернуть список."""
    raw = fetch_krasyar_akcii(max_pages=max_pages)
    out = []
    for it in raw:
        out.append(enrich_krasyar_item(it))
    return out


def store_krasyar_prices(items, store_name="Красный Яр (Красноярск)"):
    """Сохранить собранные позиции Красного Яра в nutrition_prices (store_key='krasyar')."""
    import psycopg
    import os
    url = os.environ.get("DATABASE_URL")
    if not url:
        return 0
    collected_at = datetime.now().isoformat(timespec="seconds")
    conn = psycopg.connect(url)
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM nutrition_prices WHERE store_key='krasyar'")
        cnt = 0
        for it in items:
            cur.execute(
                """INSERT INTO nutrition_prices
                   (store_key, store_name, product, title, price, price_per_kilo,
                    protein_100, fat_100, carbs_100,
                    protein_pack, fat_pack, carbs_pack, pack_g, is_weight, photo, link, collected_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    "krasyar", store_name, it.get("category", ""), it.get("title", ""),
                    it.get("price"), it.get("price_per_kilo"),
                    it.get("protein_100"), it.get("fat_100"), it.get("carbs_100"),
                    it.get("protein_pack"), it.get("fat_pack"), it.get("carbs_pack"),
                    it.get("pack_g"), it.get("is_weight"),
                    it.get("photo"), it.get("link"), collected_at,
                ),
            )
            cnt += 1
        conn.commit()
        return cnt
    finally:
        conn.close()


def collect_krasyar_from_db(categories):
    """Прочитать сохранённые позиции Красного Яра из таблицы nutrition_prices."""
    import psycopg
    import os
    url = os.environ.get("DATABASE_URL")
    if not url:
        return []
    try:
        conn = psycopg.connect(url)
        conn.row_factory = psycopg.rows.dict_row
        try:
            if categories:
                ph = ",".join(["%s"] * len(categories))
                rows = conn.execute(
                    f"SELECT * FROM nutrition_prices WHERE store_key='krasyar' AND product IN ({ph})",
                    tuple(categories),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM nutrition_prices WHERE store_key='krasyar'"
                ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()
    except Exception:
        return []