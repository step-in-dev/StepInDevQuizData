"""Unpack a desktop-exported .sidquiz or .sidcross file into a source pack directory.

Usage:
    python3 -m tools.unpack <package-file> --dest <pack-dir> [--id <pack-id>] [--lang ru|be]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from typing import Any
import zipfile

from .contracts import (
    CROSSWORD_PACKAGE_FORMAT,
    PACK_MANIFEST_NAME,
    QUIZ_PACKAGE_ENTRY,
    QUIZ_PACKAGE_FORMAT,
    SUPPORTED_LANGS,
    json_dumps_canonical,
    normalize_crossword_direction,
    slugify_title,
)


def _clean_choice(choice: dict[str, Any], qtype: str) -> dict[str, Any]:
    out: dict[str, Any] = {"text": choice.get("text") or ""}
    if qtype in ("SingleChoice", "MultipleChoice"):
        out["isCorrect"] = bool(choice.get("isCorrect", False))
    if qtype == "Matching":
        out["match"] = choice.get("match") or ""
    return out


def _clean_question(
    question: dict[str, Any],
    zf: zipfile.ZipFile,
    dest_dir: Path,
    extracted_images: dict[str, str],
) -> dict[str, Any]:
    qtype = question["type"]
    q_out: dict[str, Any] = {
        "prompt": question["prompt"],
        "type": qtype,
    }
    points = question.get("points", 1)
    if points != 1:
        q_out["points"] = points

    if qtype == "OpenText":
        q_out["acceptedAnswer"] = question.get("acceptedAnswer") or ""
        rule = question.get("openTextRule")
        if rule is not None:
            q_out["openTextRule"] = rule
    else:
        q_out["choices"] = [
            _clean_choice(c, qtype) for c in (question.get("choices") or [])
        ]

    image_path = question.get("image")
    if image_path:
        if image_path not in extracted_images:
            raw = zf.read(image_path)
            filename = Path(image_path).name
            images_dir = dest_dir / "images"
            images_dir.mkdir(parents=True, exist_ok=True)
            (images_dir / filename).write_bytes(raw)
            extracted_images[image_path] = f"images/{filename}"
        q_out["image"] = extracted_images[image_path]

    return q_out


def _write_manifest_if_missing(
    dest_dir: Path,
    kind: str,
    pack_id: str,
    lang: str,
    folder: str,
) -> None:
    manifest_path = dest_dir / PACK_MANIFEST_NAME
    if manifest_path.exists():
        return
    manifest = {
        "id": pack_id,
        "lang": lang,
        "kind": kind,
        "folder": folder,
        "title": folder,
        "description": f"Imported {kind} pack: {folder}.",
        "source": "StepInDev Quiz export",
    }
    manifest_path.write_text(json_dumps_canonical(manifest), encoding="utf-8")


def _slug_source_title(title: str) -> str:
    stripped = re.sub(r"^\d+\.\s*", "", title).strip()
    return stripped or title


def _infer_folder(entries: list[dict[str, Any]], fallback: str) -> str:
    folders = sorted({(e.get("folderName") or "").strip() for e in entries if (e.get("folderName") or "").strip()})
    if len(folders) > 1:
        raise ValueError(
            f"Пакет содержит несколько папок ({', '.join(folders)}). "
            "Разделите их при распаковке в отдельные каталоги."
        )
    return folders[0] if folders else fallback


def unpack_quiz_package(
    package_path: Path,
    dest_dir: Path,
    pack_id: str | None = None,
    lang: str = "ru",
) -> list[Path]:
    with zipfile.ZipFile(package_path, mode="r") as zf:
        raw_json = zf.read(QUIZ_PACKAGE_ENTRY).decode("utf-8-sig")
        doc = json.loads(raw_json)
        if doc.get("format") != QUIZ_PACKAGE_FORMAT:
            raise ValueError(f"Неизвестный формат пакета тестов: {doc.get('format')}")
        quizzes = doc.get("quizzes") or []
        folder = _infer_folder(quizzes, fallback=dest_dir.name)

        dest_dir.mkdir(parents=True, exist_ok=True)
        extracted_images: dict[str, str] = {}
        written: list[Path] = []
        for idx, quiz in enumerate(quizzes, start=1):
            title = (quiz.get("title") or f"quiz-{idx}").strip()
            slug = f"{idx:02d}-{slugify_title(_slug_source_title(title))}"
            item = {
                "id": slug,
                "title": title,
                "questions": [
                    _clean_question(q, zf, dest_dir, extracted_images)
                    for q in (quiz.get("questions") or [])
                ],
            }
            out_path = dest_dir / f"{slug}.json"
            out_path.write_text(json_dumps_canonical(item), encoding="utf-8")
            written.append(out_path)

    _write_manifest_if_missing(dest_dir, "quiz", pack_id or dest_dir.name, lang, folder)
    return written


def unpack_crossword_package(
    package_path: Path,
    dest_dir: Path,
    pack_id: str | None = None,
    lang: str = "ru",
) -> list[Path]:
    doc = json.loads(package_path.read_text(encoding="utf-8-sig"))
    if doc.get("format") != CROSSWORD_PACKAGE_FORMAT:
        raise ValueError(f"Неизвестный формат пакета кроссвордов: {doc.get('format')}")
    crosswords = doc.get("crosswords") or []
    folder = _infer_folder(crosswords, fallback=dest_dir.name)

    dest_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for idx, cw in enumerate(crosswords, start=1):
        title = (cw.get("title") or f"crossword-{idx}").strip()
        slug = f"{idx:02d}-{slugify_title(_slug_source_title(title))}"
        placements = [
            {
                "number": p["number"],
                "row": p["row"],
                "column": p["column"],
                "direction": normalize_crossword_direction(p["direction"]) or p["direction"],
                "answer": p["answer"],
                "clue": p["clue"],
            }
            for p in (cw.get("placements") or [])
        ]
        item: dict[str, Any] = {
            "id": slug,
            "title": title,
            "rows": cw["rows"],
            "columns": cw["columns"],
            "placements": placements,
        }
        if cw.get("entryOrder") is not None:
            item["entryOrder"] = list(cw["entryOrder"])
        out_path = dest_dir / f"{slug}.json"
        out_path.write_text(json_dumps_canonical(item), encoding="utf-8")
        written.append(out_path)

    _write_manifest_if_missing(dest_dir, "crossword", pack_id or dest_dir.name, lang, folder)
    return written


def unpack_package(
    package_path: Path,
    dest_dir: Path,
    pack_id: str | None = None,
    lang: str = "ru",
) -> list[Path]:
    if lang not in SUPPORTED_LANGS:
        raise ValueError(f"Неподдерживаемый язык '{lang}' (ожидается {SUPPORTED_LANGS}).")
    suffix = package_path.suffix.lower()
    if suffix == ".sidquiz":
        return unpack_quiz_package(package_path, dest_dir, pack_id=pack_id, lang=lang)
    if suffix == ".sidcross":
        return unpack_crossword_package(package_path, dest_dir, pack_id=pack_id, lang=lang)
    raise ValueError(f"Неподдерживаемое расширение '{suffix}' (ожидается .sidquiz или .sidcross).")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Unpack .sidquiz or .sidcross into a source pack directory.")
    parser.add_argument("package", type=Path, help="Path to .sidquiz or .sidcross file.")
    parser.add_argument("--dest", type=Path, required=True, help="Destination pack directory.")
    parser.add_argument("--id", default=None, help="Pack id for generated pack.json.")
    parser.add_argument("--lang", default="ru", choices=SUPPORTED_LANGS, help="Pack language (ru/be).")
    args = parser.parse_args(argv)

    try:
        written = unpack_package(
            args.package.resolve(),
            args.dest.resolve(),
            pack_id=args.id,
            lang=args.lang,
        )
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        print(f"Unpack failed: {exc}", file=sys.stderr)
        return 1

    print(f"Unpacked {len(written)} item(s) to {args.dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
