"""Tests for deterministic packing, bundle building, and unpack round-trips."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from tools.pack import pack_repo
from tools.tests.test_images import make_png
from tools.unpack import unpack_package
from tools.validate import validate_repo


def _write_json(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


class PackUnpackTests(unittest.TestCase):
    def test_quiz_pack_deterministic_and_roundtrips(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "repo"
        pack_dir = root / "ru" / "quizzes" / "stepindev" / "basics"
        png = make_png(10, 10)
        png_sha = hashlib.sha256(png).hexdigest()

        _write_json(
            pack_dir / "pack.json",
            {
                "id": "stepindev-basics",
                "lang": "ru",
                "kind": "quiz",
                "folder": "Основы Python",
                "title": "Основы Python",
                "description": "Тестовый пакет",
                "source": "Unit test",
            },
        )
        (pack_dir / "images").mkdir(parents=True)
        (pack_dir / "images" / "fig1.png").write_bytes(png)
        _write_json(
            pack_dir / "01-intro.json",
            {
                "id": "01-intro",
                "title": "Введение",
                "questions": [
                    {
                        "prompt": "Схема?",
                        "type": "SingleChoice",
                        "image": "images/fig1.png",
                        "choices": [
                            {"text": "A", "isCorrect": True},
                            {"text": "B"},
                        ],
                    },
                    {
                        "prompt": "Дефолтное правило должно удалиться.",
                        "type": "OpenText",
                        "acceptedAnswer": "ответ",
                        "openTextRule": {"mode": "Text", "caseSensitive": False, "ignoreWhitespace": True},
                    },
                    {
                        "prompt": "Число?",
                        "type": "OpenText",
                        "acceptedAnswer": "42",
                        "points": 3,
                        "openTextRule": {"mode": "Numeric", "caseSensitive": True, "numericTolerance": 0.5},
                    },
                ],
            },
        )

        out1 = Path(tmp.name) / "out1"
        out2 = Path(tmp.name) / "out2"
        written1 = pack_repo(root, out1)
        written2 = pack_repo(root, out2)
        self.assertEqual(len(written1), 1)
        pkg_path = written1[0]
        self.assertEqual(pkg_path.name, "stepindev-basics-ru.sidquiz")
        self.assertEqual(pkg_path.read_bytes(), written2[0].read_bytes())

        with zipfile.ZipFile(pkg_path, "r") as zf:
            names = zf.namelist()
            self.assertEqual(names, ["package.json", f"images/{png_sha}.png"])
            raw = zf.read("package.json")
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
            doc = json.loads(raw.decode("utf-8"))

        self.assertEqual(doc["format"], "stepindev.quiz.package")
        self.assertEqual(doc["version"], 2)
        self.assertEqual(doc["folders"], ["Основы Python"])
        questions = doc["quizzes"][0]["questions"]
        self.assertEqual(questions[0]["image"], f"images/{png_sha}.png")
        self.assertNotIn("openTextRule", questions[1])
        self.assertEqual(
            questions[2]["openTextRule"],
            {
                "mode": "Numeric",
                "caseSensitive": False,
                "ignoreWhitespace": False,
                "numericTolerance": 0.5,
            },
        )

        # Round-trip unpack -> validate -> pack
        roundtrip_repo = Path(tmp.name) / "rt"
        rt_pack = roundtrip_repo / "ru" / "quizzes" / "stepindev" / "basics-rt"
        unpack_package(pkg_path, rt_pack, pack_id="basics-rt", lang="ru")
        _, _, errors = validate_repo(roundtrip_repo)
        self.assertEqual(errors, [])

    def test_crossword_bundle_only_and_unpack(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "repo"
        for grade in (6, 7):
            pdir = root / "ru" / "crosswords" / "rb" / f"grade-{grade}"
            _write_json(
                pdir / "pack.json",
                {
                    "id": f"rb-g{grade}",
                    "lang": "ru",
                    "kind": "crossword",
                    "folder": f"Информатика {grade} класс",
                    "title": f"Класс {grade}",
                    "description": "Описание",
                    "source": "Тест",
                    "publish": False,
                },
            )
            _write_json(
                pdir / "01-test.json",
                {
                    "id": f"g{grade}-01",
                    "title": f"Тема {grade}",
                    "rows": 5,
                    "columns": 5,
                    "placements": [
                        {
                            "number": 2,
                            "row": 0,
                            "column": 0,
                            "direction": "down",
                            "answer": "КОД",
                            "clue": "Запись данных",
                        },
                        {
                            "number": 1,
                            "row": 2,
                            "column": 0,
                            "direction": "across",
                            "answer": "ДАТА",
                            "clue": "День и год",
                        },
                    ],
                },
            )

        _write_json(
            root / "bundles.json",
            {
                "bundles": [
                    {
                        "id": "rb-all",
                        "lang": "ru",
                        "kind": "crossword",
                        "title": "Все",
                        "packs": [
                            "ru/crosswords/rb/grade-6",
                            "ru/crosswords/rb/grade-7",
                        ],
                    }
                ]
            },
        )

        out = Path(tmp.name) / "dist"
        written = pack_repo(root, out)
        self.assertEqual([p.name for p in written], ["rb-all-ru.sidcross"])

        raw = written[0].read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
        doc = json.loads(raw.decode("utf-8"))
        self.assertEqual(doc["format"], "stepindev.crossword.package")
        self.assertEqual(doc["version"], 1)
        self.assertEqual(doc["folders"], ["Информатика 6 класс", "Информатика 7 класс"])
        self.assertEqual(len(doc["crosswords"]), 2)
        # Across comes before Down after canonical sorting
        first = doc["crosswords"][0]["placements"]
        self.assertEqual([p["direction"] for p in first], ["Across", "Down"])

        # Unpacking a multi-folder bundle into one dir should fail with a helpful message
        with self.assertRaises(ValueError):
            unpack_package(written[0], Path(tmp.name) / "bad-rt")

        # Unpacking a single-grade pack built with --only round-trips cleanly
        only_out = Path(tmp.name) / "only"
        only_written = pack_repo(root, only_out, only="rb-g6")
        rt_repo = Path(tmp.name) / "cw-rt"
        unpack_package(only_written[0], rt_repo / "ru" / "crosswords" / "rb" / "g6", pack_id="g6", lang="ru")
        _, _, errors = validate_repo(rt_repo)
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
