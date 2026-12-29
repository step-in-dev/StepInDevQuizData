"""Validate StepInDevQuizData packs, quizzes, crosswords, images, and bundles.

Usage:
    python3 -m tools.validate [--repo .] [--coverage]
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from pathlib import Path
import sys
from typing import Any

from .contracts import (
    BUNDLES_FILE_NAME,
    KIND_DIRS,
    MAX_ADDITIONAL_ACCEPTED_ANSWERS,
    MAX_CHOICES_PER_QUESTION,
    MAX_CROSSWORD_CLUE_LENGTH,
    MAX_CROSSWORD_GRID_SIZE,
    MAX_CROSSWORD_PACKAGE_BYTES,
    MAX_CROSSWORD_WORD_LENGTH,
    MAX_CROSSWORD_WORDS,
    MAX_MATCHING_PAIRS,
    MAX_PACKAGE_IMAGE_BYTES,
    MAX_QUESTION_POINTS,
    MAX_QUESTIONS_PER_QUIZ,
    MIN_CROSSWORD_WORD_LENGTH,
    MIN_MATCHING_PAIRS,
    MIN_ORDER_STEPS,
    MIN_QUESTION_POINTS,
    OPEN_TEXT_MODES,
    PACK_MANIFEST_NAME,
    QUESTION_TYPES,
    SLUG_RE,
    SUPPORTED_KINDS,
    SUPPORTED_LANGS,
    PackRef,
    compute_sha256_hex,
    discover_packs,
    inspect_image,
    is_allowed_answer_char,
    is_editable_answer_char,
    is_finite_number,
    is_fixed_separator,
    is_strict_int,
    load_bundles,
    load_json_object,
    normalize_crossword_answer,
    normalize_crossword_clue,
    normalize_crossword_direction,
    try_parse_number,
)


def _require_non_empty_str(obj: dict[str, Any], key: str, ctx: str, errors: list[str]) -> str | None:
    val = obj.get(key)
    if not isinstance(val, str) or not val.strip():
        errors.append(f"{ctx}: поле '{key}' должно быть непустой строкой.")
        return None
    return val.strip()


def validate_manifest(pack: PackRef, errors: list[str]) -> None:
    ctx = f"{pack.rel_path}/{PACK_MANIFEST_NAME}"
    manifest = pack.manifest

    pack_id = _require_non_empty_str(manifest, "id", ctx, errors)
    if pack_id is not None and not SLUG_RE.match(pack_id):
        errors.append(f"{ctx}: некорректный id '{pack_id}' (ожидается ^[a-z0-9]+(?:-[a-z0-9]+)*$).")

    lang = _require_non_empty_str(manifest, "lang", ctx, errors)
    parts = Path(pack.rel_path).parts
    if lang is not None:
        if lang not in SUPPORTED_LANGS:
            errors.append(f"{ctx}: неподдерживаемый lang '{lang}' (ожидается {SUPPORTED_LANGS}).")
        elif len(parts) < 1 or parts[0] != lang:
            errors.append(f"{ctx}: lang '{lang}' не совпадает с верхним каталогом '{parts[0] if parts else ''}'.")

    kind = _require_non_empty_str(manifest, "kind", ctx, errors)
    if kind is not None:
        if kind not in SUPPORTED_KINDS:
            errors.append(f"{ctx}: неподдерживаемый kind '{kind}' (ожидается {SUPPORTED_KINDS}).")
        else:
            expected_dir = KIND_DIRS[kind]
            if len(parts) < 2 or parts[1] != expected_dir:
                errors.append(
                    f"{ctx}: kind '{kind}' должен лежать в каталоге '{expected_dir}/'."
                )

    _require_non_empty_str(manifest, "folder", ctx, errors)
    _require_non_empty_str(manifest, "title", ctx, errors)
    _require_non_empty_str(manifest, "description", ctx, errors)
    _require_non_empty_str(manifest, "source", ctx, errors)

    if "publish" in manifest and not isinstance(manifest["publish"], bool):
        errors.append(f"{ctx}: поле 'publish' должно быть логическим значением.")


def _validate_open_text_rule(
    question: dict[str, Any],
    accepted_answer: str,
    qctx: str,
    errors: list[str],
) -> None:
    rule = question.get("openTextRule")
    if rule is None:
        return
    if not isinstance(rule, dict):
        errors.append(f"{qctx}: openTextRule должен быть объектом.")
        return

    mode = rule.get("mode", "Text")
    if not isinstance(mode, str) or mode not in OPEN_TEXT_MODES:
        errors.append(
            f"{qctx}: недопустимый openTextRule.mode '{mode}' "
            f"(ожидается одно из: {', '.join(sorted(OPEN_TEXT_MODES))})."
        )
        return

    for flag in ("caseSensitive", "ignoreWhitespace"):
        if flag in rule and rule[flag] is not None and not isinstance(rule[flag], bool):
            errors.append(f"{qctx}: openTextRule.{flag} должен быть булевым значением.")

    tolerance = rule.get("numericTolerance")
    if tolerance is not None:
        if not is_finite_number(tolerance) or float(tolerance) < 0:
            errors.append(f"{qctx}: openTextRule.numericTolerance должен быть числом >= 0.")

    extras = rule.get("additionalAcceptedAnswers")
    valid_extras: list[str] = []
    if extras is not None:
        if not isinstance(extras, list):
            errors.append(f"{qctx}: openTextRule.additionalAcceptedAnswers должен быть массивом.")
        else:
            if len(extras) > MAX_ADDITIONAL_ACCEPTED_ANSWERS:
                errors.append(
                    f"{qctx}: слишком много дополнительных ответов "
                    f"({len(extras)} > {MAX_ADDITIONAL_ACCEPTED_ANSWERS})."
                )
            for idx, extra in enumerate(extras):
                if not isinstance(extra, str) or not extra.strip():
                    errors.append(f"{qctx}: дополнительный ответ #{idx + 1} пустой.")
                else:
                    valid_extras.append(extra)

    if mode == "Numeric":
        if accepted_answer.strip() and not try_parse_number(accepted_answer):
            errors.append(f"{qctx}: в режиме Numeric acceptedAnswer должен быть числом ('{accepted_answer}').")
        for idx, extra in enumerate(valid_extras):
            if not try_parse_number(extra):
                errors.append(
                    f"{qctx}: в режиме Numeric дополнительный ответ #{idx + 1} должен быть числом ('{extra}')."
                )


def _validate_question_image(
    image_ref: Any,
    pack: PackRef,
    qctx: str,
    referenced_images: set[Path],
    image_bytes_by_hash: dict[str, int],
    errors: list[str],
) -> None:
    if image_ref is None:
        return
    if not isinstance(image_ref, str) or not image_ref.strip():
        errors.append(f"{qctx}: поле 'image' должно быть непустым относительным путём.")
        return
    if (
        not image_ref.startswith("images/")
        or len(image_ref) <= len("images/")
        or ".." in image_ref
        or "\\" in image_ref
    ):
        errors.append(
            f"{qctx}: недопустимый путь изображения '{image_ref}' (ожидается 'images/<file>' без '..' и '\\')."
        )
        return

    pack_root = pack.path.resolve()
    full_path = (pack.path / image_ref).resolve()
    try:
        full_path.relative_to(pack_root)
    except ValueError:
        errors.append(f"{qctx}: путь изображения '{image_ref}' выходит за пределы каталога пакета.")
        return

    if not full_path.is_file():
        errors.append(f"{qctx}: файл изображения не найден: '{image_ref}'.")
        return

    referenced_images.add(full_path)
    try:
        raw = full_path.read_bytes()
        inspect_image(raw)
    except (OSError, ValueError) as exc:
        errors.append(f"{qctx}: ошибка изображения '{image_ref}': {exc}")
        return

    digest = compute_sha256_hex(raw)
    image_bytes_by_hash.setdefault(digest, len(raw))


def _validate_choice_list(
    raw_choices: Any,
    qctx: str,
    errors: list[str],
) -> list[dict[str, Any]] | None:
    if raw_choices is None:
        return []
    if not isinstance(raw_choices, list):
        errors.append(f"{qctx}: поле 'choices' должно быть массивом.")
        return None
    if len(raw_choices) > MAX_CHOICES_PER_QUESTION:
        errors.append(
            f"{qctx}: слишком много вариантов ({len(raw_choices)} > {MAX_CHOICES_PER_QUESTION})."
        )
    parsed: list[dict[str, Any]] = []
    for cidx, choice in enumerate(raw_choices):
        if not isinstance(choice, dict):
            errors.append(f"{qctx}, вариант #{cidx + 1}: должен быть объектом.")
            return None
        if "isCorrect" in choice and not isinstance(choice["isCorrect"], bool):
            errors.append(f"{qctx}, вариант #{cidx + 1}: isCorrect должен быть булевым значением.")
        if "text" in choice and choice["text"] is not None and not isinstance(choice["text"], str):
            errors.append(f"{qctx}, вариант #{cidx + 1}: text должен быть строкой.")
        if "match" in choice and choice["match"] is not None and not isinstance(choice["match"], str):
            errors.append(f"{qctx}, вариант #{cidx + 1}: match должен быть строкой.")
        parsed.append(choice)
    return parsed


def _validate_single_question(
    question: Any,
    qctx: str,
    pack: PackRef,
    referenced_images: set[Path],
    image_bytes_by_hash: dict[str, int],
    errors: list[str],
) -> None:
    if not isinstance(question, dict):
        errors.append(f"{qctx}: вопрос должен быть объектом.")
        return

    _require_non_empty_str(question, "prompt", qctx, errors)

    qtype = question.get("type")
    if not isinstance(qtype, str) or qtype not in QUESTION_TYPES:
        errors.append(
            f"{qctx}: недопустимый тип '{qtype}' "
            f"(ожидается одно из: {', '.join(sorted(QUESTION_TYPES))})."
        )
        return

    points = question.get("points", 1)
    if not is_strict_int(points) or not (MIN_QUESTION_POINTS <= points <= MAX_QUESTION_POINTS):
        errors.append(
            f"{qctx}: points должен быть целым числом от {MIN_QUESTION_POINTS} до {MAX_QUESTION_POINTS}."
        )

    accepted = question.get("acceptedAnswer", "")
    if accepted is None:
        accepted = ""
    if not isinstance(accepted, str):
        errors.append(f"{qctx}: acceptedAnswer должен быть строкой.")
        accepted = ""

    if qtype != "OpenText" and question.get("openTextRule") is not None:
        errors.append(f"{qctx}: openTextRule разрешён только для вопросов типа OpenText.")

    _validate_question_image(
        question.get("image"), pack, qctx, referenced_images, image_bytes_by_hash, errors
    )

    choices = _validate_choice_list(question.get("choices"), qctx, errors)
    if choices is None:
        return

    if qtype in ("SingleChoice", "MultipleChoice"):
        if accepted != "":
            errors.append(f"{qctx}: acceptedAnswer должен быть пустым для {qtype}.")
        if len(choices) < 2:
            errors.append(f"{qctx}: для {qtype} нужно не меньше 2 вариантов.")
        correct_count = 0
        for cidx, ch in enumerate(choices):
            text = ch.get("text") or ""
            if not text.strip():
                errors.append(f"{qctx}, вариант #{cidx + 1}: пустой текст.")
            if (ch.get("match") or "") != "":
                errors.append(f"{qctx}, вариант #{cidx + 1}: match запрещён для {qtype}.")
            if ch.get("isCorrect") is True:
                correct_count += 1
        if qtype == "SingleChoice" and correct_count != 1:
            errors.append(f"{qctx}: у SingleChoice должен быть ровно 1 верный вариант (получено {correct_count}).")
        elif qtype == "MultipleChoice" and correct_count < 1:
            errors.append(f"{qctx}: у MultipleChoice должен быть хотя бы 1 верный вариант.")
    elif qtype == "OpenText":
        if choices:
            errors.append(f"{qctx}: у OpenText не должно быть вариантов choices.")
        if not accepted.strip():
            errors.append(f"{qctx}: у OpenText должен быть непустой acceptedAnswer.")
        _validate_open_text_rule(question, accepted, qctx, errors)
    elif qtype == "Order":
        if accepted != "":
            errors.append(f"{qctx}: acceptedAnswer должен быть пустым для Order.")
        if len(choices) < MIN_ORDER_STEPS:
            errors.append(f"{qctx}: у Order должно быть не меньше {MIN_ORDER_STEPS} шагов.")
        for cidx, ch in enumerate(choices):
            text = ch.get("text") or ""
            if not text.strip():
                errors.append(f"{qctx}, шаг #{cidx + 1}: пустой текст.")
            if ch.get("isCorrect") is True:
                errors.append(f"{qctx}, шаг #{cidx + 1}: isCorrect запрещён для Order.")
            if (ch.get("match") or "") != "":
                errors.append(f"{qctx}, шаг #{cidx + 1}: match запрещён для Order.")
    elif qtype == "Matching":
        if accepted != "":
            errors.append(f"{qctx}: acceptedAnswer должен быть пустым для Matching.")
        if not (MIN_MATCHING_PAIRS <= len(choices) <= MAX_MATCHING_PAIRS):
            errors.append(
                f"{qctx}: у Matching должно быть от {MIN_MATCHING_PAIRS} до {MAX_MATCHING_PAIRS} пар "
                f"(получено {len(choices)})."
            )
        for cidx, ch in enumerate(choices):
            text = ch.get("text") or ""
            match = ch.get("match") or ""
            if not text.strip():
                errors.append(f"{qctx}, пара #{cidx + 1}: пустой термин (text).")
            if not match.strip():
                errors.append(f"{qctx}, пара #{cidx + 1}: пустое значение (match).")
            if ch.get("isCorrect") is True:
                errors.append(f"{qctx}, пара #{cidx + 1}: isCorrect запрещён для Matching.")


def validate_quiz_pack(pack: PackRef, errors: list[str]) -> tuple[list[str], dict[str, int]]:
    """Validate all quizzes and images in a quiz pack. Returns (titles, image_bytes_by_hash)."""
    titles: list[str] = []
    referenced_images: set[Path] = set()
    image_bytes_by_hash: dict[str, int] = {}

    item_files = pack.item_files()
    for item_path in item_files:
        ctx = f"{pack.rel_path}/{item_path.name}"
        try:
            doc = load_json_object(item_path)
        except (OSError, ValueError) as exc:
            errors.append(f"{ctx}: {exc}")
            continue

        title = _require_non_empty_str(doc, "title", ctx, errors)
        if title is not None:
            titles.append(title)

        questions = doc.get("questions")
        if not isinstance(questions, list) or len(questions) == 0:
            errors.append(f"{ctx}: поле 'questions' должно быть непустым массивом.")
            continue
        if len(questions) > MAX_QUESTIONS_PER_QUIZ:
            errors.append(
                f"{ctx}: слишком много вопросов ({len(questions)} > {MAX_QUESTIONS_PER_QUIZ})."
            )

        for qidx, question in enumerate(questions):
            _validate_single_question(
                question,
                f"{ctx} [вопрос #{qidx + 1}]",
                pack,
                referenced_images,
                image_bytes_by_hash,
                errors,
            )

    images_dir = pack.path / "images"
    if images_dir.is_dir():
        for file_path in sorted(images_dir.rglob("*")):
            if not file_path.is_file():
                continue
            resolved = file_path.resolve()
            if resolved not in referenced_images:
                rel = file_path.relative_to(pack.path).as_posix()
                errors.append(f"{pack.rel_path}/{rel}: неиспользуемое изображение (orphan).")

    total_image_bytes = sum(image_bytes_by_hash.values())
    if total_image_bytes > MAX_PACKAGE_IMAGE_BYTES:
        errors.append(
            f"{pack.rel_path}: суммарный размер уникальных изображений превышает "
            f"{MAX_PACKAGE_IMAGE_BYTES // (1024 * 1024)} МБ ({total_image_bytes} байт)."
        )

    return titles, image_bytes_by_hash


def _cell_at(row: int, column: int, direction: str, offset: int) -> tuple[int, int]:
    return (row, column + offset) if direction == "Across" else (row + offset, column)


def _in_bounds(row: int, column: int, rows: int, columns: int) -> bool:
    return 0 <= row < rows and 0 <= column < columns


def _validate_crossword_placements(
    rows: int,
    columns: int,
    placements: list[Any],
    ctx: str,
    errors: list[str],
) -> None:
    cells: dict[tuple[int, int], str] = {}
    seen_answers: set[str] = set()
    numbers_by_start: dict[tuple[int, int], int] = {}
    starts_by_number: dict[int, tuple[int, int]] = {}
    valid_placements: list[tuple[int, int, str, str]] = []

    for pidx, placement in enumerate(placements):
        pctx = f"{ctx} [слово #{pidx + 1}]"
        if not isinstance(placement, dict):
            errors.append(f"{pctx}: размещение должно быть объектом.")
            continue

        direction = normalize_crossword_direction(placement.get("direction"))
        if direction is None:
            errors.append(f"{pctx}: недопустимое направление '{placement.get('direction')}' (Across/Down).")
            continue

        number = placement.get("number")
        row = placement.get("row")
        column = placement.get("column")
        if not is_strict_int(number) or number < 1:
            errors.append(f"{pctx}: number должен быть целым числом >= 1.")
            continue
        if not is_strict_int(row) or not is_strict_int(column):
            errors.append(f"{pctx}: row и column должны быть целыми числами.")
            continue

        raw_answer = placement.get("answer")
        if not isinstance(raw_answer, str):
            errors.append(f"{pctx}: answer должен быть строкой.")
            continue
        answer = normalize_crossword_answer(raw_answer)
        if not answer:
            errors.append(f"{pctx}: пустое слово.")
            continue
        if " " in answer:
            errors.append(f"{pctx}: слово «{answer}» содержит пробелы.")
            continue
        if not all(is_allowed_answer_char(ch) for ch in answer):
            errors.append(
                f"{pctx}: слово «{answer}» может содержать только буквы, цифры, дефис и апостроф."
            )
            continue
        if not any(is_editable_answer_char(ch) for ch in answer):
            errors.append(
                f"{pctx}: слово «{answer}» должно содержать хотя бы одну букву или цифру."
            )
            continue
        if len(answer) < MIN_CROSSWORD_WORD_LENGTH or len(answer) > MAX_CROSSWORD_WORD_LENGTH:
            errors.append(
                f"{pctx}: длина слова «{answer}» должна быть от {MIN_CROSSWORD_WORD_LENGTH} "
                f"до {MAX_CROSSWORD_WORD_LENGTH} (получено {len(answer)})."
            )
            continue

        raw_clue = placement.get("clue")
        if not isinstance(raw_clue, str):
            errors.append(f"{pctx}: у слова «{answer}» описание должно быть строкой.")
            continue
        clue = normalize_crossword_clue(raw_clue)
        if not clue:
            errors.append(f"{pctx}: у слова «{answer}» пустое описание.")
        elif len(clue) > MAX_CROSSWORD_CLUE_LENGTH:
            errors.append(
                f"{pctx}: у слова «{answer}» описание длиннее {MAX_CROSSWORD_CLUE_LENGTH} символов "
                f"(получено {len(clue)})."
            )

        if answer in seen_answers:
            errors.append(f"{pctx}: слово «{answer}» уже указано в этом кроссворде.")
            continue
        seen_answers.add(answer)

        end_row, end_col = _cell_at(row, column, direction, len(answer) - 1)
        if not _in_bounds(row, column, rows, columns) or not _in_bounds(end_row, end_col, rows, columns):
            errors.append(f"{pctx}: слово «{answer}» выходит за пределы сетки {rows}x{columns}.")
            continue

        collision = False
        for offset, ch in enumerate(answer):
            pos = _cell_at(row, column, direction, offset)
            existing = cells.get(pos)
            if existing is not None:
                if existing != ch:
                    errors.append(
                        f"{pctx}: на пересечении не совпадают буквы для «{answer}» "
                        f"(строка {pos[0] + 1}, столбец {pos[1] + 1}: '{existing}' != '{ch}')."
                    )
                    collision = True
                    break
                if is_fixed_separator(existing):
                    errors.append(
                        f"{pctx}: слова не могут пересекаться на дефисе или апострофе "
                        f"(строка {pos[0] + 1}, столбец {pos[1] + 1})."
                    )
                    collision = True
                    break
        if collision:
            continue

        for offset, ch in enumerate(answer):
            pos = _cell_at(row, column, direction, offset)
            cells[pos] = ch

        start = (row, column)
        if start in numbers_by_start and numbers_by_start[start] != number:
            errors.append(f"{pctx}: у одной начальной клетки {start} несколько номеров.")
        numbers_by_start[start] = number

        if number in starts_by_number and starts_by_number[number] != start:
            errors.append(f"{pctx}: номер {number} используется в разных клетках.")
        starts_by_number[number] = start

        valid_placements.append((row, column, direction, answer))

    for row, column, direction, answer in valid_placements:
        before = _cell_at(row, column, direction, -1)
        if before in cells:
            errors.append(f"{ctx}: слово «{answer}» начинается не с границы (есть буква перед началом).")
        after = _cell_at(row, column, direction, len(answer))
        if after in cells:
            errors.append(f"{ctx}: слово «{answer}» не заканчивается на границе (есть буква после конца).")


def validate_crossword_pack(pack: PackRef, errors: list[str]) -> list[str]:
    titles: list[str] = []
    for item_path in pack.item_files():
        ctx = f"{pack.rel_path}/{item_path.name}"
        try:
            doc = load_json_object(item_path)
        except (OSError, ValueError) as exc:
            errors.append(f"{ctx}: {exc}")
            continue

        title = _require_non_empty_str(doc, "title", ctx, errors)
        if title is not None:
            titles.append(title)

        entry_order = doc.get("entryOrder")
        if entry_order is not None:
            if not isinstance(entry_order, list) or not all(isinstance(item, str) for item in entry_order):
                errors.append(f"{ctx}: поле 'entryOrder' должно быть массивом строк.")

        rows = doc.get("rows")
        columns = doc.get("columns")
        if not is_strict_int(rows) or not (1 <= rows <= MAX_CROSSWORD_GRID_SIZE):
            errors.append(f"{ctx}: rows должен быть целым числом от 1 до {MAX_CROSSWORD_GRID_SIZE}.")
            continue
        if not is_strict_int(columns) or not (1 <= columns <= MAX_CROSSWORD_GRID_SIZE):
            errors.append(f"{ctx}: columns должен быть целым числом от 1 до {MAX_CROSSWORD_GRID_SIZE}.")
            continue

        placements = doc.get("placements")
        if not isinstance(placements, list) or len(placements) == 0:
            errors.append(f"{ctx}: поле 'placements' должно быть непустым массивом.")
            continue
        if len(placements) > MAX_CROSSWORD_WORDS:
            errors.append(f"{ctx}: слишком много слов ({len(placements)} > {MAX_CROSSWORD_WORDS}).")
            continue

        _validate_crossword_placements(rows, columns, placements, ctx, errors)

    return titles


def validate_bundles(
    bundles: list[dict[str, Any]],
    packs_by_rel: dict[str, PackRef],
    seen_pack_ids: set[tuple[str, str]],
    errors: list[str],
) -> set[str]:
    seen_bundle_ids: set[tuple[str, str]] = set()
    bundled_packs: set[str] = set()

    for idx, bundle in enumerate(bundles):
        bctx = f"{BUNDLES_FILE_NAME} [bundle #{idx + 1}]"
        if not isinstance(bundle, dict):
            errors.append(f"{bctx}: элемент должен быть объектом.")
            continue
        bundle_id = _require_non_empty_str(bundle, "id", bctx, errors)
        if bundle_id is not None and not SLUG_RE.match(bundle_id):
            errors.append(f"{bctx}: некорректный id '{bundle_id}'.")
        lang = _require_non_empty_str(bundle, "lang", bctx, errors)
        if lang is not None and lang not in SUPPORTED_LANGS:
            errors.append(f"{bctx}: неподдерживаемый lang '{lang}'.")
        kind = _require_non_empty_str(bundle, "kind", bctx, errors)
        if kind is not None and kind not in SUPPORTED_KINDS:
            errors.append(f"{bctx}: неподдерживаемый kind '{kind}'.")
        _require_non_empty_str(bundle, "title", bctx, errors)

        if bundle_id and lang:
            key = (bundle_id, lang)
            if key in seen_pack_ids:
                errors.append(f"{bctx}: id '{bundle_id}' ({lang}) конфликтует с отдельным пакетом.")
            if key in seen_bundle_ids:
                errors.append(f"{bctx}: дубликат бандла '{bundle_id}' ({lang}).")
            seen_bundle_ids.add(key)

        pack_paths = bundle.get("packs")
        if not isinstance(pack_paths, list) or not pack_paths:
            errors.append(f"{bctx}: поле 'packs' должно быть непустым массивом путей.")
            continue

        seen_in_bundle: set[str] = set()
        for rel in pack_paths:
            if not isinstance(rel, str) or rel not in packs_by_rel:
                errors.append(f"{bctx}: пакет '{rel}' не найден.")
                continue
            if rel in seen_in_bundle:
                errors.append(f"{bctx}: пакет '{rel}' указан дважды.")
                continue
            seen_in_bundle.add(rel)
            bundled_packs.add(rel)
            pack = packs_by_rel[rel]
            if lang and pack.lang != lang:
                errors.append(f"{bctx}: у пакета '{rel}' lang='{pack.lang}', ожидается '{lang}'.")
            if kind and pack.kind != kind:
                errors.append(f"{bctx}: у пакета '{rel}' kind='{pack.kind}', ожидается '{kind}'.")

    return bundled_packs


def validate_repo(repo_root: Path) -> tuple[list[PackRef], list[dict[str, Any]], list[str]]:
    """Validate the whole repository and return (packs, bundles, errors)."""
    packs, errors = discover_packs(repo_root)
    bundles, bundle_errors = load_bundles(repo_root)
    errors.extend(bundle_errors)

    packs_by_rel: dict[str, PackRef] = {}
    seen_pack_ids: set[tuple[str, str]] = set()
    titles_by_scope: dict[tuple[str, str, str], str] = {}

    for pack in packs:
        packs_by_rel[pack.rel_path] = pack
        validate_manifest(pack, errors)

        if pack.pack_id and pack.lang:
            id_key = (pack.pack_id, pack.lang)
            if id_key in seen_pack_ids:
                errors.append(
                    f"{pack.rel_path}/{PACK_MANIFEST_NAME}: дубликат пары (id='{pack.pack_id}', lang='{pack.lang}')."
                )
            seen_pack_ids.add(id_key)

        if pack.kind == "quiz":
            titles, _ = validate_quiz_pack(pack, errors)
        elif pack.kind == "crossword":
            titles = validate_crossword_pack(pack, errors)
        else:
            titles = []

        for title in titles:
            scope = (pack.lang, pack.kind, pack.folder)
            title_key = (scope[0], scope[1], scope[2], title.strip().casefold())
            if title_key in titles_by_scope:
                errors.append(
                    f"{pack.rel_path}: дубликат названия «{title}» в папке «{pack.folder}» "
                    f"({pack.lang}/{pack.kind}), уже есть в {titles_by_scope[title_key]}."
                )
            else:
                titles_by_scope[title_key] = pack.rel_path

    bundled_packs = validate_bundles(bundles, packs_by_rel, seen_pack_ids, errors)

    for pack in packs:
        if not pack.publish and pack.rel_path not in bundled_packs:
            errors.append(
                f"{pack.rel_path}/{PACK_MANIFEST_NAME}: publish=false, но пакет не включён ни в один бандл в {BUNDLES_FILE_NAME}."
            )

    # Guard against oversized standalone artifacts where easily checkable
    for pack in packs:
        if pack.kind == "crossword" and pack.publish:
            approx = sum(p.stat().st_size for p in pack.item_files())
            if approx > MAX_CROSSWORD_PACKAGE_BYTES:
                errors.append(f"{pack.rel_path}: кроссворд-пакет превышает 2 МиБ.")

    return packs, bundles, errors


def format_coverage(packs: list[PackRef]) -> str:
    """Format RU vs BE translation parity summary."""
    items_by_lang: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for pack in packs:
        rel_after_lang = Path(pack.rel_path).relative_to(pack.lang).as_posix()
        items_by_lang[pack.lang][rel_after_lang] = {p.name for p in pack.item_files()}

    all_pack_keys = sorted(
        set(items_by_lang["ru"].keys()) | set(items_by_lang["be"].keys())
    )
    lines = ["RU/BE coverage:"]
    if not all_pack_keys:
        lines.append("  (no packs found)")
        return "\n".join(lines)

    for key in all_pack_keys:
        ru_items = items_by_lang["ru"].get(key, set())
        be_items = items_by_lang["be"].get(key, set())
        total = len(ru_items | be_items)
        missing_be = sorted(ru_items - be_items)
        missing_ru = sorted(be_items - ru_items)
        parts = [f"  {key}: ru={len(ru_items)}/{total}, be={len(be_items)}/{total}"]
        if missing_be and be_items:
            parts.append(f" (missing be: {', '.join(missing_be)})")
        if missing_ru and ru_items:
            parts.append(f" (missing ru: {', '.join(missing_ru)})")
        lines.append("".join(parts))

    ru_total = sum(len(v) for v in items_by_lang["ru"].values())
    be_total = sum(len(v) for v in items_by_lang["be"].values())
    lines.append(f"  Total items: ru={ru_total}, be={be_total}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate StepInDevQuizData repository.")
    parser.add_argument("--repo", type=Path, default=Path("."), help="Repository root path.")
    parser.add_argument(
        "--coverage", action="store_true", help="Print RU vs BE translation coverage report."
    )
    args = parser.parse_args(argv)

    repo_root = args.repo.resolve()
    packs, bundles, errors = validate_repo(repo_root)

    if args.coverage:
        print(format_coverage(packs))

    if errors:
        print(f"Validation failed with {len(errors)} error(s):", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    item_count = sum(len(pack.item_files()) for pack in packs)
    print(
        f"Validation passed: {len(packs)} pack(s), {item_count} item(s), {len(bundles)} bundle(s)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
