"""Build the iPod model lookup from libgpod's tables.

Usage: python tools/ipod_models_build.py PATH/itdb_device.c PATH/itdb.h

Reads three tables from libgpod (https://sourceforge.net/projects/gtkpod/,
src/itdb_device.c and src/itdb.h, GNU LGPL 2.1 or later), adds the iPods that
are newer than libgpod (APPLE_WIKI_MODELS below) and writes

  db/sql/ipod_models.sql   the lookup tables and their rows, applied to the
                           database by the indexer after schema.sql
  docs/ipod-models.md      every type, colour and size as one list

The libgpod files are not kept in this repository; run this again with a newer
copy of them to refresh both outputs. Apple's A numbers are not in libgpod:
they are the model numbers printed on the back of each iPod, kept in
GENERATIONS below.
"""
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SQL_OUT = REPO / "db" / "sql" / "ipod_models.sql"
DOC_OUT = REPO / "docs" / "ipod-models.md"

# libgpod generation -> (our key, type, generation number, Apple's A number).
# The type and generation follow the list Apple's support pages use; libgpod
# has three "Classic" generations where Apple prints one A number on all.
GENERATIONS = {
    "FIRST": ("ipod_1", "iPod Classic", 1, "M8541"),
    "SECOND": ("ipod_2", "iPod Classic", 2, "A1019"),
    "THIRD": ("ipod_3", "iPod Classic", 3, "A1040"),
    "FOURTH": ("ipod_4", "iPod Classic", 4, "A1059"),
    "PHOTO": ("photo", "iPod Photo / Color", None, "A1099"),
    "VIDEO_1": ("video_1", "iPod Classic Video", 5, "A1136"),
    "VIDEO_2": ("video_2", "iPod Classic Video", 5, "A1136"),
    "CLASSIC_1": ("classic_1", "iPod Classic", 6, "A1238"),
    "CLASSIC_2": ("classic_2", "iPod Classic", 6, "A1238"),
    "CLASSIC_3": ("classic_3", "iPod Classic", 7, "A1238"),
    "MINI_1": ("mini_1", "iPod Mini", 1, "A1051"),
    "MINI_2": ("mini_2", "iPod Mini", 2, "A1051"),
    "NANO_1": ("nano_1", "iPod Nano", 1, "A1137"),
    "NANO_2": ("nano_2", "iPod Nano", 2, "A1199"),
    "NANO_3": ("nano_3", "iPod Nano", 3, "A1236"),
    "NANO_4": ("nano_4", "iPod Nano", 4, "A1285"),
    "NANO_5": ("nano_5", "iPod Nano", 5, "A1320"),
    "NANO_6": ("nano_6", "iPod Nano", 6, "A1366"),
    "SHUFFLE_1": ("shuffle_1", "iPod Shuffle", 1, "A1112"),
    "SHUFFLE_2": ("shuffle_2", "iPod Shuffle", 2, "A1204"),
    "SHUFFLE_3": ("shuffle_3", "iPod Shuffle", 3, "A1271"),
    "SHUFFLE_4": ("shuffle_4", "iPod Shuffle", 4, "A1373"),
    "TOUCH_1": ("touch_1", "iPod Touch", 1, "A1213"),
    "TOUCH_2": ("touch_2", "iPod Touch", 2, "A1288"),
    "TOUCH_3": ("touch_3", "iPod Touch", 3, "A1318"),
    "TOUCH_4": ("touch_4", "iPod Touch", 4, "A1367"),
    "IPHONE_1": ("iphone_1", "iPhone", 1, None),
    "IPHONE_2": ("iphone_2", "iPhone", 2, None),
    "IPHONE_3": ("iphone_3", "iPhone", 3, None),
    "IPHONE_4": ("iphone_4", "iPhone", 4, None),
    "IPAD_1": ("ipad_1", "iPad", 1, None),
    "MOBILE": ("mobile", "Mobile phone", None, None),
}
# iPods newer than libgpod. (key, type, generation, name, A number)
# One touch 5 model carries its own A number, so it has its own row.
NEWER = [
    ("nano_7", "iPod Nano", 7, "Nano (7th Gen.)", "A1446"),
    ("touch_5", "iPod Touch", 5, "Touch (5th Gen.)", "A1421"),
    ("touch_5_a1509", "iPod Touch", 5, "Touch (5th Gen., A1509)", "A1509"),
    ("touch_6", "iPod Touch", 6, "Touch (6th Gen.)", "A1574"),
    ("touch_7", "iPod Touch", 7, "Touch (7th Gen.)", "A2178"),
]
# Their models: (Apple's model number, generation key, colour, GB, serial-number
# endings). From The Apple Wiki, pages "Models/iPod" and "Models/iPod touch"
# (https://theapplewiki.com/wiki/Models, Creative Commons Attribution-ShareAlike),
# read 2026-12-27. "(PRODUCT)RED" is written "Red", as libgpod writes it. A
# number that starts with 3 is an in-store demonstration unit.
APPLE_WIKI_MODELS = [
    ('MD475', 'nano_7', 'Pink', 16, ['F0GD', 'F0GM']),
    ('MD476', 'nano_7', 'Yellow', 16, ['F0GF', 'F0GN']),
    ('MD477', 'nano_7', 'Blue', 16, ['F0GG', 'F0GP']),
    ('MD478', 'nano_7', 'Green', 16, ['F0GH', 'F0GQ']),
    ('MD479', 'nano_7', 'Purple', 16, ['F0GJ', 'F0GR']),
    ('MD480', 'nano_7', 'Silver', 16, ['F0GK', 'F0GT']),
    ('MD481', 'nano_7', 'Slate', 16, ['F0GL', 'F0GV']),
    ('MD744', 'nano_7', 'Red', 16, ['F4LN', 'F4LP']),
    ('ME971', 'nano_7', 'Space Gray', 16, ['FJQ1']),
    ('MKMV2', 'nano_7', 'Pink', 16, ['GK60']),
    ('MKMX2', 'nano_7', 'Gold', 16, ['GK61']),
    ('MKN02', 'nano_7', 'Blue', 16, ['GK62']),
    ('MKN22', 'nano_7', 'Silver', 16, ['GK63']),
    ('MKN52', 'nano_7', 'Space Gray', 16, ['GK64']),
    ('MKN72', 'nano_7', 'Red', 16, ['GK65']),
    ('MD723', 'touch_5', 'Black & Slate', 32, []),
    ('MD724', 'touch_5', 'Black & Slate', 64, []),
    ('MGG32', 'touch_5', 'Blue', 16, []),
    ('MD717', 'touch_5', 'Blue', 32, []),
    ('MD718', 'touch_5', 'Blue', 64, []),
    ('MGFY2', 'touch_5', 'Pink', 16, []),
    ('MC903', 'touch_5', 'Pink', 32, []),
    ('MC904', 'touch_5', 'Pink', 64, []),
    ('MGG72', 'touch_5', 'Red', 16, []),
    ('MD749', 'touch_5', 'Red', 32, []),
    ('MD750', 'touch_5', 'Red', 64, []),
    ('MGG52', 'touch_5', 'White & Silver', 16, []),
    ('MD720', 'touch_5', 'White & Silver', 32, []),
    ('ME108', 'touch_5', 'White & Silver', 32, []),
    ('MD721', 'touch_5', 'White & Silver', 64, []),
    ('MGG82', 'touch_5', 'Space Gray', 16, []),
    ('ME978', 'touch_5', 'Space Gray', 32, []),
    ('ME979', 'touch_5', 'Space Gray', 64, []),
    ('MGG12', 'touch_5', 'Yellow', 16, []),
    ('MD714', 'touch_5', 'Yellow', 32, []),
    ('MD715', 'touch_5', 'Yellow', 64, []),
    ('ME643', 'touch_5_a1509', 'Black & Silver', 16, []),
    ('MKH22', 'touch_6', 'Blue', 16, []),
    ('3A650', 'touch_6', 'Blue', 16, []),
    ('MKHV2', 'touch_6', 'Blue', 32, []),
    ('MKHE2', 'touch_6', 'Blue', 64, []),
    ('MKWP2', 'touch_6', 'Blue', 128, []),
    ('MKH02', 'touch_6', 'Gold', 16, []),
    ('MKHT2', 'touch_6', 'Gold', 32, []),
    ('MKHC2', 'touch_6', 'Gold', 64, []),
    ('MKWM2', 'touch_6', 'Gold', 128, []),
    ('MKGX2', 'touch_6', 'Pink', 16, []),
    ('MKHQ2', 'touch_6', 'Pink', 32, []),
    ('MKGW2', 'touch_6', 'Pink', 64, []),
    ('MKWK2', 'touch_6', 'Pink', 128, []),
    ('MKH82', 'touch_6', 'Red', 16, []),
    ('MKJ22', 'touch_6', 'Red', 32, []),
    ('MKHN2', 'touch_6', 'Red', 64, []),
    ('MKWW2', 'touch_6', 'Red', 128, []),
    ('MKH42', 'touch_6', 'Silver', 16, []),
    ('3A651', 'touch_6', 'Silver', 16, []),
    ('MKHX2', 'touch_6', 'Silver', 32, []),
    ('MKHJ2', 'touch_6', 'Silver', 64, []),
    ('MKWR2', 'touch_6', 'Silver', 128, []),
    ('MKH62', 'touch_6', 'Space Gray', 16, []),
    ('3A652', 'touch_6', 'Space Gray', 16, []),
    ('MKJ02', 'touch_6', 'Space Gray', 32, []),
    ('MKHL2', 'touch_6', 'Space Gray', 64, []),
    ('MKWU2', 'touch_6', 'Space Gray', 128, []),
    ('MVHU2', 'touch_7', 'Blue', 32, []),
    ('MVJ32', 'touch_7', 'Blue', 128, []),
    ('MVJC2', 'touch_7', 'Blue', 256, []),
    ('MVHT2', 'touch_7', 'Gold', 32, []),
    ('MVJ22', 'touch_7', 'Gold', 128, []),
    ('MVJ92', 'touch_7', 'Gold', 256, []),
    ('MVHR2', 'touch_7', 'Pink', 32, []),
    ('MVHY2', 'touch_7', 'Pink', 128, []),
    ('MVJ82', 'touch_7', 'Pink', 256, []),
    ('MVHX2', 'touch_7', 'Red', 32, []),
    ('3F761', 'touch_7', 'Red', 32, []),
    ('MVJ72', 'touch_7', 'Red', 128, []),
    ('MVJF2', 'touch_7', 'Red', 256, []),
    ('MVHV2', 'touch_7', 'Silver', 32, []),
    ('MVJ52', 'touch_7', 'Silver', 128, []),
    ('MVJD2', 'touch_7', 'Silver', 256, []),
    ('MVHW2', 'touch_7', 'Space Gray', 32, []),
    ('MVJ62', 'touch_7', 'Space Gray', 128, []),
    ('MVJE2', 'touch_7', 'Space Gray', 256, []),
]
# Rows of libgpod's table that are placeholders, not models.
PLACEHOLDERS = {"Invalid", "Unknown"}


def enum_names(header: str, typedef: str, prefix: str) -> list[str]:
    """The members of one C enum in itdb.h, in order, without their prefix."""
    body = re.search(r"typedef enum \{([^}]*)\}\s*" + typedef + ";", header).group(1)
    return [m[len(prefix):] for m in re.findall(r"\b(" + prefix + r"\w+)", body)]


def string_table(source: str, name: str) -> list[str]:
    """The strings of one `N_("...")` table in itdb_device.c, in order."""
    body = re.search(name + r"\s*\[\]\s*=\s*\{(.*?)\};", source, re.S).group(1)
    return re.findall(r'N_\("([^"]*)"\)', body)


def block(source: str, name: str) -> str:
    """The body of one C array initialiser, comments removed."""
    body = re.search(name + r"\s*\[\]\s*=\s*\{(.*?)\n\};", source, re.S).group(1)
    return re.sub(r"/\*.*?\*/", "", body, flags=re.S)


def colour_of(model: str) -> str | None:
    """The colour libgpod names in a model name: "Nano (Black)" -> "Black",
    "Video U2" -> "U2". None when the name has none ("Grayscale", "iPad")."""
    m = re.search(r"\(([A-Za-z]+)\)$", model)
    if m:
        return m.group(1)
    return "U2" if model.endswith(" U2") else None


def order_number(model_number: str) -> str:
    """Apple's model number as the lookup key: without its first character
    when that is a letter ("MD475" -> "D475"), which is libgpod's rule."""
    return model_number[1:] if model_number[0].isalpha() else model_number


def newer_models() -> tuple[list[dict], list[tuple[str, str]]]:
    """(models, serial endings) of the iPods that are newer than libgpod."""
    prefix = {"nano": "Nano", "touch": "Touch"}
    models, serials = [], []
    for number, key, colour, gb, endings in APPLE_WIKI_MODELS:
        models.append({
            "order_number": order_number(number), "key": key, "model": f"{prefix[key.split('_')[0]]} ({colour})",
            "color": colour, "capacity_gb": float(gb), "music_dirs": None, "source": "The Apple Wiki",
        })
        serials += [(ending, order_number(number)) for ending in endings]
    return models, serials


def read_libgpod(device_c: str, header: str) -> tuple[list[dict], list[tuple[str, str]], dict[str, str]]:
    """(models, serials, generation names) from the two libgpod files."""
    model_ids = enum_names(header, "Itdb_IpodModel", "ITDB_IPOD_MODEL_")
    gen_ids = enum_names(header, "Itdb_IpodGeneration", "ITDB_IPOD_GENERATION_")
    model_names = dict(zip(model_ids, string_table(device_c, "ipod_model_name_table")))
    gen_names = dict(zip(gen_ids, string_table(device_c, "ipod_generation_name_table")))
    assert len(model_names) == len(model_ids) and len(gen_names) == len(gen_ids), "name tables and enums differ in length"

    models = []
    row = re.compile(r'\{\s*"([^"]+)"\s*,\s*(-?[\d.]+)\s*,\s*ITDB_IPOD_MODEL_(\w+)\s*,\s*ITDB_IPOD_GENERATION_(\w+)\s*,\s*(\d+)\s*\}')
    for number, capacity, model, generation, dirs in row.findall(block(device_c, "ipod_info_table")):
        if number in PLACEHOLDERS:
            continue
        size = float(capacity)
        models.append({
            "order_number": number, "generation": generation, "model": model_names[model],
            "color": colour_of(model_names[model]), "capacity_gb": size if size > 0 else None, "music_dirs": int(dirs),
            "source": "libgpod",
        })

    serials = re.findall(r'\{\s*"(\w+)"\s*,\s*"(\w+)"\s*\}', block(device_c, "serial_to_model_mapping"))
    return models, serials, gen_names


def sql_text(value) -> str:
    """One value as an SQL literal."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return f"{value:g}"
    return "'" + str(value).replace("'", "''") + "'"


def insert(table: str, columns: list[str], rows: list[tuple], key: list[str]) -> str:
    """An INSERT that also brings existing rows up to date (`key` is the primary key)."""
    values = ",\n".join("  (" + ", ".join(sql_text(v) for v in r) + ")" for r in rows)
    updates = ", ".join(f"{c} = excluded.{c}" for c in columns if c not in key)
    action = f"DO UPDATE SET {updates}" if updates else "DO NOTHING"
    return f"INSERT INTO {table} ({', '.join(columns)}) VALUES\n{values}\nON CONFLICT ({', '.join(key)}) {action};\n"


SQL_HEAD = """-- iPod models: lookup tables for telling which iPod is connected.
--
-- Rows with source 'libgpod' in ipod_models, their rows in ipod_serials and the
-- names of their generations come from libgpod
-- (https://sourceforge.net/projects/gtkpod/), file src/itdb_device.c:
-- ipod_info_table, serial_to_model_mapping and ipod_generation_name_table.
-- Copyright (C) 2002-2007 Jorg Schuler and the gtkpod project; the serial table
-- was taken by them from podsleuth. Licensed under the GNU Lesser General Public
-- License, version 2.1 or (at your option) any later version:
-- https://www.gnu.org/licenses/old-licenses/lgpl-2.1.html
-- Rows with source 'The Apple Wiki' (the nano 7 and the touch 5 to 7, which are
-- newer than libgpod) come from https://theapplewiki.com/wiki/Models, pages
-- "Models/iPod" and "Models/iPod touch", Creative Commons Attribution-ShareAlike.
-- The A numbers are Apple's model numbers, printed on the back of each iPod.
--
-- Generated by tools/ipod_models_build.py: change that, not this file.
-- Applied by the indexer on every start, after schema.sql (and by db/initdb on
-- an empty database). Read by web/app/ipodmodels.py, which finds the model of
-- a connected iPod.
--
-- How to look an iPod up:
--   by order number  iPod_Control/Device/SysInfo has "ModelNumStr: MB261".
--                    Drop the first character when it is a letter ("B261") and
--                    match ipod_models.order_number.
--   by serial number the last three characters of the serial number (the
--                    last four on a nano 7), matched against
--                    ipod_serials.suffix, give the order number.

-- One row per generation. `a_number` is the same for generations Apple did not
-- tell apart (Classic 6 and 7, Mini 1 and 2). `ipod` is false for what libgpod
-- also lists and is no iPod: the iPhones, the iPad and the mobile phones; those
-- have no A number here.
CREATE TABLE IF NOT EXISTS ipod_generations (
  key        text PRIMARY KEY,   -- 'nano_3'
  type       text NOT NULL,      -- 'iPod Nano'
  generation int,                -- 3; NULL where the type has no generations
  name       text NOT NULL,      -- libgpod's name: 'Nano Video (3rd Gen.)'
  a_number   text,               -- 'A1236'
  ipod       boolean NOT NULL DEFAULT true
);
ALTER TABLE ipod_generations ADD COLUMN IF NOT EXISTS ipod boolean NOT NULL DEFAULT true;

-- One row per order number: a type in one colour and one size.
CREATE TABLE IF NOT EXISTS ipod_models (
  order_number text PRIMARY KEY,                                  -- 'B261'
  generation   text NOT NULL REFERENCES ipod_generations (key),
  model        text NOT NULL,                                     -- libgpod's name: 'Nano (Black)'
  color        text,                                              -- 'Black'; NULL when libgpod names none
  capacity_gb  numeric,                                           -- 8; 0.5 is 512 MB; NULL when unknown
  music_dirs   int,                                               -- number of iPod_Control/Music/Fnn folders; NULL when unknown
  source       text NOT NULL DEFAULT 'libgpod'                    -- 'libgpod' or 'The Apple Wiki'
);
ALTER TABLE ipod_models ALTER COLUMN music_dirs DROP NOT NULL;
ALTER TABLE ipod_models ADD COLUMN IF NOT EXISTS source text NOT NULL DEFAULT 'libgpod';

-- The end of a serial number -> order number: three characters, four on a
-- nano 7. libgpod lists two endings twice, with different models (WEE, YX7):
-- both rows are kept.
CREATE TABLE IF NOT EXISTS ipod_serials (
  suffix       text NOT NULL,                                     -- 'YXX'
  order_number text NOT NULL REFERENCES ipod_models (order_number),
  PRIMARY KEY (suffix, order_number)
);

"""


def size_text(gb: float | None) -> str:
    """8.0 -> "8 GB", 0.5 -> "512 MB"."""
    if gb is None:
        return "–"
    return f"{round(gb * 1024)} MB" if gb < 1 else f"{gb:g} GB"


def main() -> None:
    """Read the two libgpod files named on the command line and write both outputs."""
    device_c = Path(sys.argv[1]).read_text(encoding="utf-8", errors="replace")
    header = Path(sys.argv[2]).read_text(encoding="utf-8", errors="replace")
    models, serials, gen_names = read_libgpod(device_c, header)

    used = {m["generation"] for m in models}
    missing = used - set(GENERATIONS)
    assert not missing, f"generations without an entry in GENERATIONS: {sorted(missing)}"
    generations = [(key, kind, number, gen_names[gid], a) for gid, (key, kind, number, a) in GENERATIONS.items()]
    for entry in NEWER:  # each after the last generation of its type
        last = max(i for i, g in enumerate(generations) if g[1] == entry[1])
        generations.insert(last + 1, entry)
    generations = [g + (g[1].startswith("iPod"),) for g in generations]
    for m in models:
        m["key"] = GENERATIONS[m["generation"]][0]
    more_models, more_serials = newer_models()
    models += more_models
    numbers = [m["order_number"] for m in models]
    assert len(numbers) == len(set(numbers)), "an order number is listed twice"
    assert {m["key"] for m in models} <= {g[0] for g in generations}, "a model names a generation that is not listed"

    known = {m["order_number"] for m in models}
    dropped = [(s, n) for s, n in serials if n not in known]
    serials = [(s, n) for s, n in serials if n in known] + more_serials
    serials = list(dict.fromkeys(serials))
    twice = sorted({s for s, _ in serials if sum(1 for x, _ in serials if x == s) > 1})

    sql = SQL_HEAD
    sql += insert("ipod_generations", ["key", "type", "generation", "name", "a_number", "ipod"], generations, ["key"]) + "\n"
    sql += insert("ipod_models", ["order_number", "generation", "model", "color", "capacity_gb", "music_dirs", "source"],
                  [(m["order_number"], m["key"], m["model"], m["color"], m["capacity_gb"], m["music_dirs"], m["source"]) for m in models],
                  ["order_number"]) + "\n"
    sql += insert("ipod_serials", ["suffix", "order_number"], serials, ["suffix", "order_number"])
    SQL_OUT.write_text(sql, encoding="utf-8", newline="\n")

    # The list: one line per type, generation, colour and size, with every
    # order number that is that combination (Mac and PC packs, later revisions).
    info = {g[0]: g for g in generations}
    order = {g[0]: i for i, g in enumerate(generations)}
    combos: dict[tuple, list[str]] = {}
    for m in models:
        combos.setdefault((m["key"], m["color"], m["capacity_gb"]), []).append(m["order_number"])
    head = ["| Type | Generation | Name | Colour | Size | A number | Order numbers |", "|---|---|---|---|---|---|---|"]
    table = {True: list(head), False: list(head)}
    for (key, colour, size), numbers in sorted(combos.items(), key=lambda c: (order[c[0][0]], c[0][2] or 0, c[0][1] or "")):
        _, kind, number, name, a_number, is_ipod = info[key]
        table[is_ipod].append(f"| {kind} | {number or '–'} | {name} | {colour or '–'} | {size_text(size)} | {a_number or '–'} | {', '.join(numbers)} |")
    ipods = sum(1 for m in models if info[m["key"]][5])
    lines = [
        "# iPod models: every type, colour and size",
        "",
        "One line per combination of type, generation, colour and size, with the order numbers that are that",
        "combination. The same rows are in the database tables `ipod_generations`, `ipod_models` and `ipod_serials`",
        "(`db/sql/ipod_models.sql`). Made by `tools/ipod_models_build.py`: change that, not this file.",
        "",
        "- **Sources:** the model table of [libgpod](https://sourceforge.net/projects/gtkpod/) (`src/itdb_device.c`,",
        "  GNU LGPL 2.1 or later) up to the nano 6 and the touch 4. The nano 7 and the touch 5 to 7 are newer than",
        "  libgpod and come from [The Apple Wiki](https://theapplewiki.com/wiki/Models) (Creative Commons",
        "  Attribution-ShareAlike). The A numbers are Apple's model numbers, printed on the back of each iPod.",
        "- **Order number:** Apple's model number without its first letter (`MB261` is `B261`). A classic iPod has",
        "  it in `iPod_Control/Device/SysInfo` as `ModelNumStr`; a touch shows it in Settings, General, About.",
        "  A number that starts with 3 is an in-store demonstration unit.",
        "- **Name:** libgpod's name for the generation; for the newer ones a name in the same style.",
        "- **Colour:** as the source names it. A dash means it names none: the iPods before the Mini, the Photo and",
        "  the first Shuffle were made in white only; U2 is the black and red U2 edition.",
        "- **One A number, two generations:** A1238 is on both Classic 6 and 7, and A1051 on both Minis. Tell them",
        "  apart by the order number.",
        "",
        f"{len(combos)} combinations, {len(models)} order numbers ({ipods} of them iPods), {len(serials)} serial-number endings"
        + (f" ({', '.join(twice)} each match two models)." if twice else "."),
        "",
        "## iPods",
        "",
        *table[True],
        "",
        "## Not iPods",
        "",
        "libgpod also lists the first iPhones, the first iPad and the mobile phones that had iTunes built in. They",
        "are in the same tables, marked `ipod = false` in `ipod_generations`, and have no A number here.",
        "",
        *table[False],
    ]
    DOC_OUT.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")

    print(f"{len(generations)} generations, {len(models)} models, {len(serials)} serial endings, {len(combos)} combinations")
    if twice:
        print("serial endings with two models:", ", ".join(twice))
    if dropped:
        print("serial endings left out (their order number is not in the model table):", ", ".join(f"{s}->{n}" for s, n in dropped))


if __name__ == "__main__":
    main()
