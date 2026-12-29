"""Tests for quiz validation rules matching QuizLimits, Quiz.cs, and QuizReadiness.cs."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from tools.tests.test_images import make_png
from tools.validate import validate_repo


def _write_json(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def _base_manifest(pack_id: str = "sample-quiz", lang: str = "ru", folder: str = "Основы") -> dict:
    return {
        "id": pack_id,
        "lang": lang,
        "kind": "quiz",
        "folder": folder,
        "title": "Sample Quiz Pack",
        "description": "Test quiz pack",
        "source": "Unit tests",
    }


def _valid_all_types_quiz(image_rel: str | None = None) -> dict:
    q1 = {
        "prompt": "Какой тип возвращает `input()`?",
        "type": "SingleChoice",
        "points": 1,
        "choices": [
            {"text": "`str`", "isCorrect": True},
            {"text": "`int`", "isCorrect": False},
        ],
    }
    if image_rel:
        q1["image"] = image_rel
    return {
        "id": "01-all",
        "title": "Все типы вопросов",
        "questions": [
            q1,
            {
                "prompt": "Выберите верные имена переменных.",
                "type": "MultipleChoice",
                "points": 2,
                "choices": [
                    {"text": "`a_1`", "isCorrect": True},
                    {"text": "`1a`", "isCorrect": False},
                    {"text": "`total`", "isCorrect": True},
                ],
            },
            {
                "prompt": "Чему равно `2 + 2`?",
                "type": "OpenText",
                "acceptedAnswer": "4",
                "openTextRule": {"mode": "Numeric", "numericTolerance": 0.01, "additionalAcceptedAnswers": ["4,0"]},
            },
            {
                "prompt": "Что выведет программа?",
                "type": "OpenText",
                "acceptedAnswer": "1\n2",
                "openTextRule": {"mode": "ProgramOutput", "ignoreWhitespace": True},
            },
            {
                "prompt": "Расставьте шаги по порядку.",
                "type": "Order",
                "choices": [
                    {"text": "`x = int(input())`"},
                    {"text": "`y = x * 2`"},
                    {"text": "`print(y)`"},
                ],
            },
            {
                "prompt": "Сопоставьте тип и значение.",
                "type": "Matching",
                "choices": [
                    {"text": "`int`", "match": "`42`"},
                    {"text": "`float`", "match": "`3.14`"},
                    {"text": "`str`", "match": "`\"a\"`"},
                ],
            },
        ],
    }


class ValidateQuizzesTests(unittest.TestCase):
    def _create_repo(self, quiz: dict, manifest: dict | None = None, images: dict[str, bytes] | None = None) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        pack_dir = root / "ru" / "quizzes" / "stepindev" / "sample"
        _write_json(pack_dir / "pack.json", manifest or _base_manifest())
        _write_json(pack_dir / "01-quiz.json", quiz)
        if images:
            for name, content in images.items():
                img_path = pack_dir / "images" / name
                img_path.parent.mkdir(parents=True, exist_ok=True)
                img_path.write_bytes(content)
        return root

    def test_valid_all_question_types_and_image(self) -> None:
        root = self._create_repo(
            _valid_all_types_quiz(image_rel="images/diagram.png"),
            images={"diagram.png": make_png(32, 32)},
        )
        _, _, errors = validate_repo(root)
        self.assertEqual(errors, [])

    def test_rejects_orphaned_image(self) -> None:
        root = self._create_repo(
            _valid_all_types_quiz(),
            images={"unused.png": make_png(8, 8)},
        )
        _, _, errors = validate_repo(root)
        self.assertTrue(any("orphan" in e for e in errors), errors)

    def test_rejects_open_text_rule_on_choice_question(self) -> None:
        quiz = _valid_all_types_quiz()
        quiz["questions"][0]["openTextRule"] = {"mode": "Text"}
        root = self._create_repo(quiz)
        _, _, errors = validate_repo(root)
        self.assertTrue(any("openTextRule" in e for e in errors), errors)

    def test_rejects_non_numeric_answer_in_numeric_mode(self) -> None:
        quiz = {
            "title": "Bad numeric",
            "questions": [
                {
                    "prompt": "Число?",
                    "type": "OpenText",
                    "acceptedAnswer": "пять",
                    "openTextRule": {"mode": "Numeric"},
                }
            ],
        }
        root = self._create_repo(quiz)
        _, _, errors = validate_repo(root)
        self.assertTrue(any("Numeric" in e for e in errors), errors)

    def test_rejects_bad_single_choice_correct_count(self) -> None:
        quiz = {
            "title": "Two correct",
            "questions": [
                {
                    "prompt": "Вопрос?",
                    "type": "SingleChoice",
                    "choices": [
                        {"text": "A", "isCorrect": True},
                        {"text": "B", "isCorrect": True},
                    ],
                }
            ],
        }
        root = self._create_repo(quiz)
        _, _, errors = validate_repo(root)
        self.assertTrue(any("ровно 1" in e for e in errors), errors)

    def test_rejects_matching_and_order_bounds(self) -> None:
        quiz = {
            "title": "Bounds",
            "questions": [
                {
                    "prompt": "Order",
                    "type": "Order",
                    "choices": [{"text": "1"}, {"text": "2"}],
                },
                {
                    "prompt": "Matching",
                    "type": "Matching",
                    "choices": [{"text": f"k{i}", "match": f"v{i}"} for i in range(7)],
                },
            ],
        }
        root = self._create_repo(quiz)
        _, _, errors = validate_repo(root)
        self.assertEqual(len(errors), 2, errors)

    def test_rejects_duplicate_titles_in_same_folder_across_packs(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        q = _valid_all_types_quiz()
        _write_json(root / "ru/quizzes/a/pack1/pack.json", _base_manifest(pack_id="pack-1", folder="Shared"))
        _write_json(root / "ru/quizzes/a/pack1/01.json", q)
        _write_json(root / "ru/quizzes/a/pack2/pack.json", _base_manifest(pack_id="pack-2", folder="Shared"))
        _write_json(root / "ru/quizzes/a/pack2/01.json", q)
        _, _, errors = validate_repo(root)
        self.assertTrue(any("дубликат названия" in e for e in errors), errors)

    def test_rejects_invalid_points_and_bool_points(self) -> None:
        quiz = {
            "title": "Points",
            "questions": [
                {
                    "prompt": "P?",
                    "type": "OpenText",
                    "points": True,
                    "acceptedAnswer": "ok",
                },
                {
                    "prompt": "P2?",
                    "type": "OpenText",
                    "points": 6,
                    "acceptedAnswer": "ok",
                },
            ],
        }
        root = self._create_repo(quiz)
        _, _, errors = validate_repo(root)
        self.assertEqual(len(errors), 2, errors)


if __name__ == "__main__":
    unittest.main()
