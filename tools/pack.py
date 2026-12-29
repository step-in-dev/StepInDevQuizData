"""Build deterministic .sidquiz and .sidcross packages from StepInDevQuizData.

Usage:
    python3 -m tools.pack [--repo .] [--out dist] [--exported-at 2026-01-01T00:00:00Z] [--only ID] [--release-version v1.2.0]
"""

from __future__ import annotations

import argparse
import datetime
from pathlib import Path
import sys
from typing import Any
import zipfile

from .contracts import (
    CROSSWORD_PACKAGE_FORMAT,
    CROSSWORD_PACKAGE_VERSION,
    DEFAULT_EXPORTED_AT,
    DETERMINISTIC_ZIP_DATE_TIME,
    KIND_EXTENSIONS,
    MAX_CROSSWORD_PACKAGE_BYTES,
    MAX_PACKAGE_IMAGE_BYTES,
    QUIZ_IMAGES_PREFIX,
    QUIZ_PACKAGE_ENTRY,
    QUIZ_PACKAGE_FORMAT,
    QUIZ_PACKAGE_VERSION,
    RELEASE_VERSION_RE,
    PackRef,
    compute_sha256_hex,
    inspect_image,
    json_dumps_canonical,
    load_json_object,
    normalize_crossword_answer,
    normalize_crossword_clue,
    normalize_crossword_direction,
    normalize_open_text_rule,
)
from .validate import validate_repo


def _build_quiz_entry(
    pack: PackRef,
    item_path: Path,
    images: dict[str, bytes],
) -> dict[str, Any]:
    doc = load_json_object(item_path)
    questions_out: list[dict[str, Any]] = []

    for question in doc["questions"]:
        qtype = question["type"]
        choices_out = [
            {
                "text": choice.get("text") or "",
                "isCorrect": bool(choice.get("isCorrect", False)),
                "match": choice.get("match") or "",
            }
            for choice in (question.get("choices") or [])
        ]

        q_out: dict[str, Any] = {
            "prompt": question["prompt"],
            "type": qtype,
            "acceptedAnswer": question.get("acceptedAnswer") or "",
            "choices": choices_out,
            "points": question.get("points", 1),
        }

        image_ref = question.get("image")
        if image_ref:
            raw = (pack.path / image_ref).read_bytes()
            ext, _, _ = inspect_image(raw)
            digest = compute_sha256_hex(raw)
            archive_path = f"{QUIZ_IMAGES_PREFIX}{digest}.{ext}"
            images.setdefault(archive_path, raw)
            q_out["image"] = archive_path

        if qtype == "OpenText":
            normalized_rule = normalize_open_text_rule(question.get("openTextRule"))
            if normalized_rule is not None:
                q_out["openTextRule"] = normalized_rule

        questions_out.append(q_out)

    return {
        "folderName": pack.folder,
        "title": doc["title"].strip(),
        "questions": questions_out,
    }


def _collect_unique_folders(packs: list[PackRef]) -> list[str]:
    folders: list[str] = []
    seen: set[str] = set()
    for pack in packs:
        if pack.folder not in seen:
            seen.add(pack.folder)
            folders.append(pack.folder)
    return folders


def _validate_exported_at(value: str) -> str:
    trimmed = value.strip()
    if not trimmed:
        raise ValueError("Параметр --exported-at не может быть пустым.")
    try:
        datetime.datetime.fromisoformat(trimmed)
    except ValueError as exc:
        raise ValueError(
            f"Некорректная дата --exported-at '{value}': ожидается ISO-8601."
        ) from exc
    return trimmed


def _normalize_release_version(value: str | None) -> str | None:
    if value is None:
        return None
    trimmed = value.strip()
    if not trimmed or not RELEASE_VERSION_RE.match(trimmed):
        raise ValueError(
            f"Некорректная версия релиза '{value}': допустимы только латиница, цифры, '.', '_', '-'."
        )
    return trimmed


def _with_package_metadata(
    document: dict[str, Any],
    *,
    package_id: str | None,
    package_title: str | None,
    package_version: str | None,
) -> dict[str, Any]:
    if package_id and package_id.strip():
        document["packageId"] = package_id.strip()
    if package_title and package_title.strip():
        document["packageTitle"] = package_title.strip()
    if package_version and package_version.strip():
        document["packageVersion"] = package_version.strip()
    return document


def build_quiz_package_bytes(
    packs: list[PackRef],
    exported_at: str,
    *,
    package_id: str | None = None,
    package_title: str | None = None,
    package_version: str | None = None,
) -> bytes:
    """Build deterministic .sidquiz ZIP bytes from one or more quiz packs."""
    import io

    images: dict[str, bytes] = {}
    quizzes: list[dict[str, Any]] = []
    for pack in packs:
        for item_path in pack.item_files():
            quizzes.append(_build_quiz_entry(pack, item_path, images))

    total_image_bytes = sum(len(data) for data in images.values())
    if total_image_bytes > MAX_PACKAGE_IMAGE_BYTES:
        raise ValueError(
            f"Суммарный размер изображений ({total_image_bytes} байт) превышает лимит "
            f"{MAX_PACKAGE_IMAGE_BYTES} байт."
        )

    document = _with_package_metadata(
        {
            "format": QUIZ_PACKAGE_FORMAT,
            "version": QUIZ_PACKAGE_VERSION,
            "exportedAt": exported_at,
            "folders": _collect_unique_folders(packs),
            "quizzes": quizzes,
        },
        package_id=package_id,
        package_title=package_title,
        package_version=package_version,
    )
    package_json_bytes = json_dumps_canonical(document).encode("utf-8")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        pkg_info = zipfile.ZipInfo(QUIZ_PACKAGE_ENTRY, date_time=DETERMINISTIC_ZIP_DATE_TIME)
        pkg_info.compress_type = zipfile.ZIP_DEFLATED
        pkg_info.external_attr = 0o644 << 16
        zf.writestr(pkg_info, package_json_bytes)

        for archive_path in sorted(images.keys()):
            img_info = zipfile.ZipInfo(archive_path, date_time=DETERMINISTIC_ZIP_DATE_TIME)
            img_info.compress_type = zipfile.ZIP_DEFLATED
            img_info.external_attr = 0o644 << 16
            zf.writestr(img_info, images[archive_path])

    return buffer.getvalue()


def _build_crossword_entry(pack: PackRef, item_path: Path) -> dict[str, Any]:
    doc = load_json_object(item_path)
    placements_norm: list[dict[str, Any]] = []
    for p in doc["placements"]:
        direction = normalize_crossword_direction(p["direction"])
        placements_norm.append(
            {
                "number": p["number"],
                "row": p["row"],
                "column": p["column"],
                "direction": direction,
                "answer": normalize_crossword_answer(p["answer"]),
                "clue": normalize_crossword_clue(p["clue"]),
            }
        )

    # Sort identically to CrosswordLayout.FromPlacements (Across then Down by number, row, column)
    across = sorted(
        (p for p in placements_norm if p["direction"] == "Across"),
        key=lambda p: (p["number"], p["row"], p["column"]),
    )
    down = sorted(
        (p for p in placements_norm if p["direction"] == "Down"),
        key=lambda p: (p["number"], p["row"], p["column"]),
    )

    entry: dict[str, Any] = {
        "folderName": pack.folder,
        "title": doc["title"].strip(),
        "rows": doc["rows"],
        "columns": doc["columns"],
        "placements": across + down,
    }
    entry_order = doc.get("entryOrder")
    if entry_order is not None:
        entry["entryOrder"] = list(entry_order)
    return entry


def build_crossword_package_bytes(
    packs: list[PackRef],
    exported_at: str,
    *,
    package_id: str | None = None,
    package_title: str | None = None,
    package_version: str | None = None,
) -> bytes:
    """Build deterministic .sidcross JSON bytes from one or more crossword packs."""
    crosswords: list[dict[str, Any]] = []
    for pack in packs:
        for item_path in pack.item_files():
            crosswords.append(_build_crossword_entry(pack, item_path))

    document = _with_package_metadata(
        {
            "format": CROSSWORD_PACKAGE_FORMAT,
            "version": CROSSWORD_PACKAGE_VERSION,
            "exportedAt": exported_at,
            "folders": _collect_unique_folders(packs),
            "crosswords": crosswords,
        },
        package_id=package_id,
        package_title=package_title,
        package_version=package_version,
    )
    data = json_dumps_canonical(document).encode("utf-8")
    if len(data) > MAX_CROSSWORD_PACKAGE_BYTES:
        raise ValueError(
            f"Размер пакета кроссвордов ({len(data)} байт) превышает лимит "
            f"{MAX_CROSSWORD_PACKAGE_BYTES} байт."
        )
    return data


def _build_artifact(
    kind: str,
    packs: list[PackRef],
    exported_at: str,
    *,
    package_id: str | None = None,
    package_title: str | None = None,
    package_version: str | None = None,
) -> bytes:
    if kind == "quiz":
        return build_quiz_package_bytes(
            packs,
            exported_at,
            package_id=package_id,
            package_title=package_title,
            package_version=package_version,
        )
    if kind == "crossword":
        return build_crossword_package_bytes(
            packs,
            exported_at,
            package_id=package_id,
            package_title=package_title,
            package_version=package_version,
        )
    raise ValueError(f"Неизвестный тип пакета: {kind}")


def pack_repo(
    repo_root: Path,
    out_dir: Path,
    exported_at: str = DEFAULT_EXPORTED_AT,
    only: str | None = None,
    release_version: str | None = None,
) -> list[Path]:
    """Validate and build all publishable packs and bundles into out_dir."""
    normalized_exported_at = _validate_exported_at(exported_at)
    normalized_version = _normalize_release_version(release_version)

    packs, bundles, errors = validate_repo(repo_root)
    if errors:
        detail = "\n".join(f"  - {e}" for e in errors)
        raise ValueError(f"Validation failed with {len(errors)} error(s):\n{detail}")

    packs_by_rel = {pack.rel_path: pack for pack in packs}
    targets: list[tuple[str, str, str, str, list[PackRef]]] = []

    for pack in packs:
        if pack.publish or only == pack.pack_id:
            if only is None or only == pack.pack_id:
                targets.append((pack.pack_id, pack.title, pack.lang, pack.kind, [pack]))

    for bundle in bundles:
        bundle_id = bundle["id"]
        if only is not None and only != bundle_id:
            continue
        bundle_title = str(bundle.get("title", "")).strip()
        bundle_packs = [packs_by_rel[rel] for rel in bundle["packs"]]
        targets.append((bundle_id, bundle_title, bundle["lang"], bundle["kind"], bundle_packs))

    if only is not None and not targets:
        raise ValueError(f"Пакет или бандл '{only}' не найден.")

    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    version_suffix = f"-{normalized_version}" if normalized_version else ""
    for target_id, target_title, lang, kind, target_packs in targets:
        ext = KIND_EXTENSIONS[kind]
        out_path = out_dir / f"{target_id}-{lang}{version_suffix}{ext}"
        payload = _build_artifact(
            kind,
            target_packs,
            normalized_exported_at,
            package_id=target_id,
            package_title=target_title,
            package_version=normalized_version,
        )
        out_path.write_bytes(payload)
        written.append(out_path)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build .sidquiz and .sidcross packages.")
    parser.add_argument("--repo", type=Path, default=Path("."), help="Repository root path.")
    parser.add_argument("--out", type=Path, default=Path("dist"), help="Output directory.")
    parser.add_argument(
        "--exported-at",
        default=DEFAULT_EXPORTED_AT,
        help=f"ISO-8601 UTC timestamp for exportedAt (default: {DEFAULT_EXPORTED_AT}).",
    )
    parser.add_argument(
        "--only",
        default=None,
        help="Build only the specified pack or bundle id (allows publish=false packs).",
    )
    parser.add_argument(
        "--release-version",
        default=None,
        help="Optional release tag/version embedded in metadata and output filename (e.g. v1.2.0).",
    )
    args = parser.parse_args(argv)

    try:
        written = pack_repo(
            args.repo.resolve(),
            args.out.resolve(),
            exported_at=args.exported_at,
            only=args.only,
            release_version=args.release_version,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    for path in written:
        print(f"Built {path} ({path.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
