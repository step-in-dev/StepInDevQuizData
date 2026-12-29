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


def _write_quiz_pack(
    pack_dir: Path,
    *,
    pack_id: str = "stepindev-basics",
    title: str = "Основы Python",
    item_title: str = "Введение",
    image: bytes | None = None,
) -> None:
    _write_json(
        pack_dir / "pack.json",
        {
            "id": pack_id,
            "lang": "ru",
            "kind": "quiz",
            "folder": "Основы Python",
            "title": title,
            "description": "Тестовый пакет",
            "source": "Unit test",
        },
    )
    questions: list[dict] = [
        {
            "prompt": "Схема?",
            "type": "SingleChoice",
            "choices": [
                {"text": "A", "isCorrect": True},
                {"text": "B"},
            ],
        }
    ]
    if image is not None:
        (pack_dir / "images").mkdir(parents=True, exist_ok=True)
        (pack_dir / "images" / "fig1.png").write_bytes(image)
        questions[0]["image"] = "images/fig1.png"
        questions.extend(
            [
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
            ]
        )
    _write_json(
        pack_dir / "01-intro.json",
        {
            "id": "01-intro",
            "title": item_title,
            "questions": questions,
        },
    )


def _write_crossword_pack(
    pack_dir: Path,
    *,
    pack_id: str,
    folder: str,
    title: str,
    item_id: str,
    item_title: str,
    publish: bool = True,
) -> None:
    manifest: dict = {
        "id": pack_id,
        "lang": "ru",
        "kind": "crossword",
        "folder": folder,
        "title": title,
        "description": "Описание",
        "source": "Тест",
    }
    if not publish:
        manifest["publish"] = False
    _write_json(pack_dir / "pack.json", manifest)
    _write_json(
        pack_dir / "01-test.json",
        {
            "id": item_id,
            "title": item_title,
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


class PackUnpackTests(unittest.TestCase):
    def test_quiz_pack_deterministic_and_roundtrips(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "repo"
        png = make_png(10, 10)
        png_sha = hashlib.sha256(png).hexdigest()
        _write_quiz_pack(root / "ru" / "quizzes" / "stepindev" / "basics", image=png)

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
        self.assertEqual(doc["packageId"], "stepindev-basics")
        self.assertEqual(doc["packageTitle"], "Основы Python")
        self.assertNotIn("packageVersion", doc)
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
            _write_crossword_pack(
                root / "ru" / "crosswords" / "rb" / f"grade-{grade}",
                pack_id=f"rb-g{grade}",
                folder=f"Информатика {grade} класс",
                title=f"Класс {grade}",
                item_id=f"g{grade}-01",
                item_title=f"Тема {grade}",
                publish=False,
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
        self.assertEqual(doc["packageId"], "rb-all")
        self.assertEqual(doc["packageTitle"], "Все")
        self.assertNotIn("packageVersion", doc)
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

    def test_release_version_and_exported_at_metadata_and_determinism(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "repo"

        _write_quiz_pack(
            root / "ru" / "quizzes" / "stepindev" / "basics",
            title="Основы Python — тесты",
            item_title="1. Введение",
        )
        _write_crossword_pack(
            root / "ru" / "crosswords" / "rb" / "grade-6",
            pack_id="rb-g6",
            folder="Информатика 6 класс",
            title="Информатика 6 класс — кроссворды",
            item_id="g6-01",
            item_title="1. Информация и информатика",
        )

        exported_at = "2026-12-29T19:49:00+03:00"
        expected_utc = "2026-12-29T16:49:00Z"
        out1 = Path(tmp.name) / "rel1"
        out2 = Path(tmp.name) / "rel2"
        written1 = pack_repo(root, out1, exported_at=exported_at, release_version="v1.2.0")
        written2 = pack_repo(root, out2, exported_at=expected_utc, release_version="v1.2.0")

        self.assertEqual(
            sorted(p.name for p in written1),
            [
                "rb-g6-ru-v1.2.0.sidcross",
                "stepindev-basics-ru-v1.2.0.sidquiz",
            ],
        )
        for p1, p2 in zip(sorted(written1), sorted(written2), strict=True):
            self.assertEqual(p1.read_bytes(), p2.read_bytes())

        quiz_pkg = out1 / "stepindev-basics-ru-v1.2.0.sidquiz"
        with zipfile.ZipFile(quiz_pkg, "r") as zf:
            quiz_doc = json.loads(zf.read("package.json").decode("utf-8"))
        self.assertEqual(quiz_doc["packageId"], "stepindev-basics")
        self.assertEqual(quiz_doc["packageTitle"], "Основы Python — тесты")
        self.assertEqual(quiz_doc["packageVersion"], "v1.2.0")
        self.assertEqual(quiz_doc["exportedAt"], expected_utc)

        cw_pkg = out1 / "rb-g6-ru-v1.2.0.sidcross"
        cw_doc = json.loads(cw_pkg.read_text(encoding="utf-8"))
        self.assertEqual(cw_doc["packageId"], "rb-g6")
        self.assertEqual(cw_doc["packageTitle"], "Информатика 6 класс — кроссворды")
        self.assertEqual(cw_doc["packageVersion"], "v1.2.0")
        self.assertEqual(cw_doc["exportedAt"], expected_utc)

        # Unpacking numbered titles preserves full titles and avoids doubled prefixes in filenames
        quiz_rt_dir = Path(tmp.name) / "quiz-numbered-rt"
        quiz_unpacked = unpack_package(quiz_pkg, quiz_rt_dir, pack_id="stepindev-basics", lang="ru")
        self.assertEqual(len(quiz_unpacked), 1)
        self.assertEqual(quiz_unpacked[0].name, "01-введение.json")
        quiz_unpacked_doc = json.loads(quiz_unpacked[0].read_text(encoding="utf-8"))
        self.assertEqual(quiz_unpacked_doc["title"], "1. Введение")

        rt_dir = Path(tmp.name) / "cw-numbered-rt"
        unpacked = unpack_package(cw_pkg, rt_dir, pack_id="rb-g6", lang="ru")
        self.assertEqual(len(unpacked), 1)
        self.assertEqual(unpacked[0].name, "01-информация-и-информатика.json")
        unpacked_doc = json.loads(unpacked[0].read_text(encoding="utf-8"))
        self.assertEqual(unpacked_doc["title"], "1. Информация и информатика")

    def test_pack_repo_rejects_invalid_release_version_and_exported_at(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "repo"
        root.mkdir()
        out = Path(tmp.name) / "out"

        for bad_version in ("../bad", "v1 2", ""):
            with self.subTest(bad_version=bad_version):
                with self.assertRaises(ValueError):
                    pack_repo(root, out, release_version=bad_version)

        for bad_date in ("", "not-a-date", "2026-12-29", "2026-12-29T12:00:00"):
            with self.subTest(bad_date=bad_date):
                with self.assertRaises(ValueError):
                    pack_repo(root, out, exported_at=bad_date)


if __name__ == "__main__":
    unittest.main()
