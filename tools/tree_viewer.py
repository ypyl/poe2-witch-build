"""Собирает автономный HTML-план прокачки Ведьмы (PoE2 1.0, билд ED + Инфекция).

Координаты, граф и описания берутся из официального экспорта
grindinggear/poe2-skilltree-export (data.json), русские названия —
из локальной базы poe2.sqlite (лежит в основном проекте poe2).

В данные попадают:
  * всё основное дерево (оно общее для всех классов);
  * только три ветки вознесений Ведьмы: Инферналист, Маг крови, Лич.

Поверх дерева размечен путь персонажа «УлыбкаНаша» (снимок character.md на 15.12):
  * allocated — что уже взято (11 узлов, уровень 13);
  * stage 2   — «Новичок»: следующие 11 очков, примерно до 24 уровня;
  * stage 4   — «Продвинутый»: 19 очков, до ~43 уровня;
  * stage 5   — «Весь план»: оставшиеся 40 очков, до ~83 уровня;
  * stage 3   — вознесение «Лич»: Мистическое усиление -> Бездушная форма -> Вечная жизнь.
Пути считаются по графу дерева (без узлов мастерства) от уже вложенных узлов.

    python tools/tree_viewer.py
    python tools/tree_viewer.py --tree data/tree.json --db ../data/poe2.sqlite --out index.html
"""

import argparse
import collections
import json
import re
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERE = ROOT / "tools"
TEMPLATE = HERE / "tree_viewer.template.html"
TREE_CANDIDATES = [ROOT / "data" / "tree.json", ROOT.parent / ".tmp" / "tree.json"]
DB_CANDIDATES = [ROOT / "data" / "poe2.sqlite", ROOT.parent / "data" / "poe2.sqlite"]

WITCH_START = "54447"
WITCH_ASC = ("Witch1", "Witch2", "Witch3")

# Дерево для уровней: 1 — окрестность старта, 2 — маршрут «Новичка».
DEPTH_NOW = 7
DEPTH_NOVICE = 11

# Вложено у персонажа «УлыбкаНаша» (character.md, 15.12.2026, 13 уровень):
# ветка урона 5 очков, ветка щита 5 очков и «Скорость сотворения чар».
ALLOCATED = [
    "4739",
    "18845",
    "1755",
    "41965",
    "51184",
    "29502",
    "44871",
    "30346",
    "34006",
    "15408",
    "2254",
]

# Порядок шагов плана (посчитан по графу от ALLOCATED, см. docstring).
STAGE_NOVICE = [
    "36302",  # Привычные знаки
    "14666",
    "9642",  # Подавляющий щит
    "47555",
    "53697",
    "3041",
    "858",
    "58387",
    "52454",
    "46604",
    "2138",  # Впасть в безумие
]
STAGE_ADVANCED = [
    "4748",
    "17973",  # Скорая перезарядка
    "517",
    "61027",  # Благословение маны
    "39037",
    "11672",
    "48030",
    "62436",
    "3215",  # Слияние
    "47177",
    "39987",
    "18913",
    "12419",
    "56063",  # Неизбывный ужас
    "57710",
    "53975",
    "33254",
    "55104",
    "19125",  # Могучее заклинание
]
STAGE_MASTER = [
    "8569",
    "8540",
    "45230",
    "28229",
    "50485",  # Зона контроля
    "19240",
    "4847",
    "6294",
    "52429",
    "58930",
    "14934",  # Впасть в одержимость
    "8616",
    "46819",
    "14543",
    "5314",
    "29009",
    "59362",
    "62677",
    "47759",  # Шёпот рока
    "4456",
    "34058",
    "31644",
    "8349",
    "56564",
    "42077",  # Вливание сущности
    "49512",
    "15885",
    "11679",
    "7424",
    "36994",
    "27491",  # Крепкий барьер
    "12367",
    "36358",
    "19112",
    "3492",  # Пустота
    "36746",
    "40691",
    "25893",
    "51169",  # Расцвет души
    "1823",  # Освящённая корона
]
# этап -> список узлов в порядке шагов
STAGES = [(2, STAGE_NOVICE), (4, STAGE_ADVANCED), (5, STAGE_MASTER)]

# План вознесения «Лич»: Мистическое усиление -> Бездушная форма -> Вечная жизнь
LICH_PLAN = {"58932": 1, "33570": 2, "28431": 3}

# Как узлы называются в игре (в базе перевод отличается)
ALIASES = {
    "51184": "В игре — «Массовое разрушение»",
    "4739": "В игре — «Урон от чар и приспешников»",
    "18845": "В игре — «Урон от чар и приспешников»",
    "1755": "В игре — «Урон от чар и приспешников»",
    "41965": "В игре — «Урон от чар и приспешников»",
}

TAG_RE = re.compile(r"<[^>]+>")
LINK_RE = re.compile(r"\[([^\]|]+)\|([^\]]+)\]")
BRACKET_RE = re.compile(r"\[([^\]]+)\]")


def pick_path(value, candidates):
    if value:
        return Path(value)
    for c in candidates:
        if c.exists():
            return c
    raise SystemExit(
        "не найден файл: "
        + ", ".join(str(c) for c in candidates)
        + "\nукажите путь через --tree / --db"
    )


def clean_stat(text):
    s = TAG_RE.sub("", text)
    s = s.replace("{", "").replace("}", "")
    s = LINK_RE.sub(r"\2", s)
    s = BRACKET_RE.sub(r"\1", s)
    return s.strip()


def clean_stats(stats):
    lines = []
    for raw in stats or []:
        for line in clean_stat(raw).split("\n"):
            line = line.strip()
            if line:
                lines.append(line)
    return lines


def load_i18n(conn):
    ru_passive, ru_keystone, ru_asc, ru_class = {}, {}, {}, {}
    en_to_ru = {}
    for etype, nid, en, name in conn.execute(
        "select entity_type, id, en, name from entity_names_i18n where lang='ru'"
    ):
        if etype == "passive":
            ru_passive[nid] = name
            en_to_ru.setdefault(en.lower(), name)
        elif etype == "keystone":
            ru_keystone[nid] = name
            en_to_ru.setdefault(en.lower(), name)
        elif etype == "ascendancy":
            ru_asc[nid] = name
        elif etype == "class":
            ru_class[en] = name
    return ru_passive, ru_keystone, ru_asc, ru_class, en_to_ru


def node_type(n):
    flags = []
    if n.get("classStartIndex") is not None:
        return "cs", flags
    if n.get("isAscendancyStart"):
        return "as", flags
    asc = bool(n.get("ascendancyId"))
    if n.get("isMultipleChoiceOption"):
        return "o", flags
    if n.get("isMultipleChoice"):
        flags.append("mc")
    if n.get("isKeystone"):
        return "k", flags
    if n.get("isMastery"):
        return "m", flags
    if n.get("isNotable"):
        return ("an" if asc else "n"), flags
    if n.get("isJewelSocket"):
        return "j", flags
    if asc:
        return "asm", flags
    if n.get("isGenericAttribute"):
        return "a", flags
    return "s", flags


def main():
    ap = argparse.ArgumentParser(description="Сборка index.html")
    ap.add_argument("--tree", help="data.json из grindinggear/poe2-skilltree-export")
    ap.add_argument("--db", help="локальная база poe2.sqlite (для русских названий)")
    ap.add_argument("--out", default=str(ROOT / "index.html"))
    args = ap.parse_args()

    tree_path = pick_path(args.tree, TREE_CANDIDATES)
    db_path = pick_path(args.db, DB_CANDIDATES).resolve()

    with open(tree_path, encoding="utf-8") as f:
        tree = json.load(f)
    tnodes = tree["nodes"]
    groups = tree["groups"]
    classes = tree["classes"]

    conn = sqlite3.connect(f"{db_path.as_uri()}?mode=ro", uri=True)
    ru_passive, ru_keystone, ru_asc, ru_class, en_to_ru = load_i18n(conn)
    conn.close()

    # у части классов нет перевода в таблице классов — берём имя стартового узла
    for k, n in tnodes.items():
        if n.get("classStartIndex") is not None:
            ru_start = ru_passive.get(k, "")
            for i in n["classStartIndex"]:
                if i < len(classes) and classes[i]["name"] not in ru_class and ru_start:
                    ru_class[classes[i]["name"]] = ru_start[:1] + ru_start[1:].lower()

    class_ru, class_en = {}, {}
    for i, cl in enumerate(classes):
        class_ru[i] = ru_class.get(cl["name"], cl["name"])
        class_en[i] = cl["name"]

    asc_ru, asc_en = {}, {}
    for cl in classes:
        for a in cl.get("ascendancies", []):
            aid = a.get("id")
            if aid:
                asc_ru[aid] = ru_asc.get(aid, a.get("name") or aid)
                asc_en[aid] = a.get("name") or aid
    for aid, name in ru_asc.items():
        asc_ru.setdefault(aid, name)

    start_classes, start_classes_en = {}, {}
    for k, n in tnodes.items():
        if n.get("classStartIndex") is not None:
            start_classes[k] = " / ".join(
                dict.fromkeys(class_ru.get(i, str(i)) for i in n["classStartIndex"])
            )
            start_classes_en[k] = " / ".join(
                dict.fromkeys(class_en.get(i, str(i)) for i in n["classStartIndex"])
            )

    # что попадает в просмотрщик: всё основное дерево + ветки вознесений Ведьмы
    ids = []
    for k, n in tnodes.items():
        if k == "root" or not n.get("name"):
            continue
        aid = n.get("ascendancyId")
        if aid and aid not in WITCH_ASC:
            continue
        ids.append(k)
    idx = {k: i for i, k in enumerate(ids)}

    # расстояние в шагах от старта Ведьмы по основному дереву
    main = [k for k in ids if not tnodes[k].get("ascendancyId")]
    idset = set(ids)
    adj = collections.defaultdict(set)
    for k in main:
        for o in tnodes[k].get("out", []) or []:
            if o in idset and not tnodes[o].get("ascendancyId"):
                adj[k].add(o)
                adj[o].add(k)
    depth = {WITCH_START: 0}
    queue = collections.deque([WITCH_START])
    while queue:
        cur = queue.popleft()
        for nb in adj[cur]:
            if nb not in depth:
                depth[nb] = depth[cur] + 1
                queue.append(nb)

    allocated = set(ALLOCATED)
    plan = {}  # id -> (stage, step)
    step = 0
    for stage, items in STAGES:
        for nid in items:
            step += 1
            plan[nid] = (stage, step)

    missing = [
        i for i in list(allocated) + list(plan) + list(LICH_PLAN) if i not in idx
    ]
    if missing:
        raise SystemExit(f"нет узлов в экспорте дерева: {missing}")

    nodes = []
    for k in ids:
        n = tnodes[k]
        t, flags = node_type(n)
        asc_id = n.get("ascendancyId")
        asc_name = asc_ru.get(asc_id, asc_id) if asc_id else ""
        base_name = n.get("name") or ""
        ru = (
            ru_passive.get(k)
            or ru_keystone.get(k)
            or en_to_ru.get(base_name.lower())
            or ""
        )
        ru = ru.replace("\u2019", "'").strip()
        node = {
            "i": k,
            "ru": ru,
            "en": base_name.replace("\u2019", "'"),
            "t": t,
            "x": round(n["x"], 1),
            "y": round(n["y"], 1),
            "s": clean_stats(n.get("stats")),
        }
        if asc_id:
            node["a"] = asc_id
            node["an"] = asc_name
            if t == "as":
                # старт вознесения: имя = название вознесения ("Лич", а не "Некромант")
                node["ru"] = asc_name
                node["en"] = asc_en.get(asc_id, base_name)
        if k in start_classes:
            # стартовые узлы: вместо внутренних имён ("SIX") — названия классов
            node["ru"] = start_classes[k]
            node["en"] = start_classes_en[k]
            node["c"] = start_classes[k]
        if k in depth:
            node["d"] = depth[k]
        if k in allocated:
            node["al"] = 1
        if k in plan:
            node["st"], node["step"] = plan[k]
        if k in LICH_PLAN:
            node["p"] = LICH_PLAN[k]
        if k in ALIASES:
            node["alias"] = ALIASES[k]
        flavour = n.get("flavourText")
        if flavour:
            node["f"] = " ".join(flavour) if isinstance(flavour, list) else str(flavour)
        if flags:
            node["fl"] = "".join(flags)
        if n.get("isFree"):
            node["fr"] = 1
        nodes.append(node)

    # рёбра: из out; если есть явная дуга (connections с orbitX/orbitY) —
    # храним центр дуги, если узлы на одной орбите одной группы — центр группы.
    conn_map = {}
    for k in ids:
        for c in tnodes[k].get("connections", []) or []:
            to = c.get("to")
            if to in idx and c.get("orbitX") is not None:
                conn_map[(k, to)] = (c["orbitX"], c["orbitY"])

    edges = []
    seen = set()
    for k in ids:
        for o in tnodes[k].get("out", []) or []:
            if o not in idx:
                continue
            pair = (k, o) if int(k) < int(o) else (o, k)
            if pair in seen:
                continue
            seen.add(pair)
            a, b = pair
            i, j = idx[a], idx[b]
            arc = conn_map.get((a, b)) or conn_map.get((b, a))
            if arc:
                edges.append([i, j, round(arc[0], 1), round(arc[1], 1)])
                continue
            na, nb = tnodes[a], tnodes[b]
            if (
                na.get("group") == nb.get("group")
                and na.get("orbit")
                and na.get("orbit") == nb.get("orbit")
            ):
                g = groups.get(str(na["group"]))
                if g:
                    edges.append([i, j, round(g["x"], 1), round(g["y"], 1)])
                    continue
            edges.append([i, j])

    data = {
        "nodes": nodes,
        "edges": edges,
        "witch": idx.get(WITCH_START),
        "d1": DEPTH_NOW,
        "d2": DEPTH_NOVICE,
    }

    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    payload = payload.replace("</", "<\\/")

    template = TEMPLATE.read_text(encoding="utf-8")
    if "__TREE_JSON__" not in template:
        raise SystemExit("в шаблоне нет метки __TREE_JSON__")
    out = template.replace("__TREE_JSON__", payload)
    Path(args.out).write_text(out, encoding="utf-8")

    counts = collections.Counter(n["t"] for n in nodes)
    print(
        f"{args.out}: {len(nodes)} узлов, {len(edges)} связей, {len(out) / 1024:.0f} КБ"
    )
    print(
        f"взято: {len(allocated)}, план: {len(plan)} шагов "
        f"(новичок {len(STAGE_NOVICE)}, продвинутый {len(STAGE_ADVANCED)}, "
        f"весь план {len(STAGE_MASTER)}), вознесение: {len(LICH_PLAN)}"
    )
    print("типы:", dict(sorted(counts.items())))


if __name__ == "__main__":
    main()
