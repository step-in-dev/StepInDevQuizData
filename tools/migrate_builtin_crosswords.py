"""Migrate the 24 built-in Russian informatics crosswords from StepInDevQuiz.

Usage:
    python3 -m tools.migrate_builtin_crosswords \
        --src /home/viktar/projects/StepInDevQuiz/backend/StepInDev.Quiz.Application/Crosswords/BuiltIn \
        --repo .
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re

from .contracts import json_dumps_canonical, normalize_crossword_direction

GRADES = (
    {
        "file": "grade6.json",
        "dir": "ru/crosswords/informatics-rb/grade-6",
        "prefix": re.compile(r"^g6-"),
        "manifest": {
            "id": "informatics-rb-grade6-crosswords",
            "lang": "ru",
            "kind": "crossword",
            "folder": "Информатика 6 класс",
            "title": "Информатика 6 класс — кроссворды",
            "description": "8 кроссвордов по учебному пособию по информатике для 6 класса (РБ).",
            "source": "Учебное пособие «Информатика. 6 класс» (РБ)",
            "publish": False,
        },
    },
    {
        "file": "grade7.json",
        "dir": "ru/crosswords/informatics-rb/grade-7",
        "prefix": re.compile(r"^g7-"),
        "manifest": {
            "id": "informatics-rb-grade7-crosswords",
            "lang": "ru",
            "kind": "crossword",
            "folder": "Информатика 7 класс",
            "title": "Информатика 7 класс — кроссворды",
            "description": "8 кроссвордов по учебному пособию по информатике для 7 класса (РБ).",
            "source": "Учебное пособие «Информатика. 7 класс» (РБ)",
            "publish": False,
        },
    },
    {
        "file": "grade8.json",
        "dir": "ru/crosswords/informatics-rb/grade-8",
        "prefix": re.compile(r"^g8-"),
        "manifest": {
            "id": "informatics-rb-grade8-crosswords",
            "lang": "ru",
            "kind": "crossword",
            "folder": "Информатика 8 класс",
            "title": "Информатика 8 класс — кроссворды",
            "description": "8 кроссвордов по учебному пособию по информатике для 8 класса (РБ).",
            "source": "Учебное пособие «Информатика. 8 класс» (РБ)",
            "publish": False,
        },
    },
)


def migrate(src_dir: Path, repo_root: Path) -> int:
    count = 0
    for spec in GRADES:
        items = json.loads((src_dir / spec["file"]).read_text(encoding="utf-8-sig"))
        dest_dir = repo_root / spec["dir"]
        dest_dir.mkdir(parents=True, exist_ok=True)
        (dest_dir / "pack.json").write_text(
            json_dumps_canonical(spec["manifest"]), encoding="utf-8"
        )
        for item in items:
            raw_id = item["id"]
            filename = f"{spec['prefix'].sub('', raw_id)}.json"
            placements = [
                {
                    "number": p["number"],
                    "row": p["row"],
                    "column": p["column"],
                    "direction": normalize_crossword_direction(p["direction"]) or p["direction"],
                    "answer": p["answer"],
                    "clue": p["clue"],
                }
                for p in item["placements"]
            ]
            out_obj = {
                "id": raw_id,
                "title": item["title"],
                "source": item["source"],
                "rows": item["rows"],
                "columns": item["columns"],
                "placements": placements,
            }
            if item.get("entryOrder") is not None:
                out_obj["entryOrder"] = list(item["entryOrder"])
            (dest_dir / filename).write_text(
                json_dumps_canonical(out_obj), encoding="utf-8"
            )
            count += 1
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description="Migrate built-in crosswords into StepInDevQuizData.")
    parser.add_argument("--src", type=Path, required=True, help="Path to BuiltIn directory.")
    parser.add_argument("--repo", type=Path, default=Path("."), help="StepInDevQuizData repo root.")
    args = parser.parse_args()
    count = migrate(args.src.resolve(), args.repo.resolve())
    print(f"Migrated {count} crosswords.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
