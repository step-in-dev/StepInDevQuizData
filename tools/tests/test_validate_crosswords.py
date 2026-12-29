"""Tests for crossword validation rules matching CrosswordLimits and CrosswordLayout."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from tools.validate import validate_repo


def _write_json(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def _manifest(publish: bool = True) -> dict:
    return {
        "id": "cw-test",
        "lang": "ru",
        "kind": "crossword",
        "folder": "Информатика тест",
        "title": "Тестовый пакет кроссвордов",
        "description": "Описание",
        "source": "Unit tests",
        "publish": publish,
    }


def _valid_crossword() -> dict:
    # БАЙТ across at (1, 0): (1,0)=Б (1,1)=А (1,2)=Й (1,3)=Т
    # БИТ down at (1, 0): (1,0)=Б (2,0)=И (3,0)=Т
    return {
        "id": "01-bits",
        "title": "Биты и байты",
        "rows": 5,
        "columns": 5,
        "placements": [
            {
                "number": 1,
                "row": 1,
                "column": 0,
                "direction": "across",
                "answer": "БАЙТ",
                "clue": "Единица измерения информации из 8 бит",
            },
            {
                "number": 1,
                "row": 1,
                "column": 0,
                "direction": "Down",
                "answer": "БИТ",
                "clue": "Наименьшая единица информации",
            },
        ],
    }


class ValidateCrosswordsTests(unittest.TestCase):
    def _create_repo(self, cw: dict, publish: bool = True, bundles: dict | None = None) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        pack_dir = root / "ru" / "crosswords" / "test" / "p1"
        _write_json(pack_dir / "pack.json", _manifest(publish=publish))
        _write_json(pack_dir / "01-cw.json", cw)
        if bundles is not None:
            _write_json(root / "bundles.json", bundles)
        return root

    def test_valid_crossword_with_shared_start_cell(self) -> None:
        _, _, errors = validate_repo(self._create_repo(_valid_crossword()))
        self.assertEqual(errors, [])

    def test_rejects_out_of_bounds_and_grid_size(self) -> None:
        cw = _valid_crossword()
        cw["columns"] = 3
        _, _, errors = validate_repo(self._create_repo(cw))
        self.assertTrue(any("выходит за пределы" in e for e in errors), errors)

        cw2 = _valid_crossword()
        cw2["rows"] = 21
        _, _, errors2 = validate_repo(self._create_repo(cw2))
        self.assertTrue(any("от 1 до 20" in e for e in errors2), errors2)

    def test_rejects_mismatched_intersection(self) -> None:
        cw = _valid_crossword()
        cw["placements"][1]["answer"] = "КИТ"
        _, _, errors = validate_repo(self._create_repo(cw))
        self.assertTrue(any("пересечении" in e for e in errors), errors)

    def test_rejects_unbounded_word(self) -> None:
        cw = _valid_crossword()
        cw["columns"] = 7
        cw["placements"].append(
            {
                "number": 2,
                "row": 1,
                "column": 4,
                "direction": "Across",
                "answer": "ЁЖ",
                "clue": "Неожиданно примыкает к слову БАЙТ",
            }
        )
        # No longer bounded on either side
        _, _, errors = validate_repo(self._create_repo(cw))
        self.assertTrue(any("границе" in e or "не с границы" in e for e in errors), errors)

    def test_rejects_duplicate_answer_after_yo_normalization(self) -> None:
        cw = {
            "title": "Дубликат Ё/Е",
            "rows": 5,
            "columns": 5,
            "placements": [
                {"number": 1, "row": 0, "column": 0, "direction": "Across", "answer": "МЁД", "clue": "Первый"},
                {"number": 2, "row": 2, "column": 0, "direction": "Across", "answer": "МЕД", "clue": "Второй"},
            ],
        }
        _, _, errors = validate_repo(self._create_repo(cw))
        self.assertTrue(any("уже указано" in e for e in errors), errors)

    def test_rejects_duplicate_number_at_different_starts(self) -> None:
        cw = {
            "title": "Номера",
            "rows": 5,
            "columns": 5,
            "placements": [
                {"number": 1, "row": 0, "column": 0, "direction": "Across", "answer": "КОТ", "clue": "Первый"},
                {"number": 1, "row": 2, "column": 0, "direction": "Across", "answer": "ДОМ", "clue": "Второй"},
            ],
        }
        _, _, errors = validate_repo(self._create_repo(cw))
        self.assertTrue(any("разных клетках" in e for e in errors), errors)

    def test_rejects_long_clue_and_bad_chars(self) -> None:
        cw = _valid_crossword()
        cw["placements"][0]["clue"] = "а" * 201
        cw["placements"][1]["answer"] = "Б_Т"
        _, _, errors = validate_repo(self._create_repo(cw))
        self.assertTrue(any("длиннее 200" in e for e in errors), errors)
        self.assertTrue(any("недопустимые символы" in e for e in errors), errors)

    def test_rejects_unpublished_pack_not_in_any_bundle(self) -> None:
        _, _, errors = validate_repo(self._create_repo(_valid_crossword(), publish=False))
        self.assertTrue(any("publish=false" in e for e in errors), errors)

        bundles = {
            "bundles": [
                {
                    "id": "cw-bundle",
                    "lang": "ru",
                    "kind": "crossword",
                    "title": "Bundle",
                    "packs": ["ru/crosswords/test/p1"],
                }
            ]
        }
        _, _, errors_ok = validate_repo(self._create_repo(_valid_crossword(), publish=False, bundles=bundles))
        self.assertEqual(errors_ok, [])


if __name__ == "__main__":
    unittest.main()
