"""Собирает автономный HTML-просмотрщик всего дерева пассивок PoE2.

Координаты, граф и описания берутся из официального экспорта
grindinggear/poe2-skilltree-export (data.json), русские названия —
из локальной базы poe2.sqlite (лежит в основном проекте poe2).

    python tools/tree_viewer.py
    python tools/tree_viewer.py --tree data/tree.json --db ../data/poe2.sqlite --out passive-tree.html
"""

import argparse
import json
import re
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERE = ROOT / "tools"
TEMPLATE = HERE / "tree_viewer.template.html"
TREE_CANDIDATES = [ROOT / "data" / "tree.json", ROOT.parent / ".tmp" / "tree.json"]
DB_CANDIDATES = [ROOT / "data" / "poe2.sqlite", ROOT.parent / "data" / "poe2.sqlite"]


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


TAG_RE = re.compile(r"<[^>]+>")
LINK_RE = re.compile(r"\[([^\]|]+)\|([^\]]+)\]")
BRACKET_RE = re.compile(r"\[([^\]]+)\]")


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
    ap = argparse.ArgumentParser(description="Сборка passive-tree.html")
    ap.add_argument("--tree", help="data.json из grindinggear/poe2-skilltree-export")
    ap.add_argument("--db", help="локальная база poe2.sqlite (для русских названий)")
    ap.add_argument("--out", default=str(ROOT / "passive-tree.html"))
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

    class_ru = {}
    class_en = {}
    for i, cl in enumerate(classes):
        class_ru[i] = ru_class.get(cl["name"], cl["name"])
        class_en[i] = cl["name"]

    asc_ru = {}
    for cl in classes:
        for a in cl.get("ascendancies", []):
            aid = a.get("id")
            if aid:
                asc_ru[aid] = ru_asc.get(aid, a.get("name") or aid)
    for aid, name in ru_asc.items():
        asc_ru.setdefault(aid, name)

    # какие классы стартуют с узла
    start_classes = {}
    start_classes_en = {}
    for k, n in tnodes.items():
        if n.get("classStartIndex") is not None:
            names = [class_ru.get(i, str(i)) for i in n["classStartIndex"]]
            names_en = [class_en.get(i, str(i)) for i in n["classStartIndex"]]
            start_classes[k] = " / ".join(dict.fromkeys(names))
            start_classes_en[k] = " / ".join(dict.fromkeys(names_en))

    # оставляем только названные узлы (пустые заглушки будущих вознесений пропускаем)
    ids = [k for k, n in tnodes.items() if k != "root" and n.get("name")]
    idx = {k: i for i, k in enumerate(ids)}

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
        if k in start_classes:
            # стартовые узлы: вместо внутренних имён ("SIX") — названия классов
            node["ru"] = start_classes[k]
            node["en"] = start_classes_en[k]
            node["c"] = start_classes[k]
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
        "witch": idx.get("54447"),
    }

    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    payload = payload.replace("</", "<\\/")

    template = TEMPLATE.read_text(encoding="utf-8")
    if "__TREE_JSON__" not in template:
        raise SystemExit("в шаблоне нет метки __TREE_JSON__")
    out = template.replace("__TREE_JSON__", payload)
    Path(args.out).write_text(out, encoding="utf-8")

    counts = {}
    for n in nodes:
        counts[n["t"]] = counts.get(n["t"], 0) + 1
    print(
        f"{args.out}: {len(nodes)} узлов, {len(edges)} связей, {len(out) / 1024:.0f} КБ"
    )
    print("типы:", dict(sorted(counts.items())))


if __name__ == "__main__":
    main()
