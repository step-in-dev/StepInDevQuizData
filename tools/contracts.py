"""Shared format constants, normalization, image inspection, and discovery helpers.

Mirrors StepInDevQuiz domain/application contracts with zero external dependencies.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import re
import struct
from typing import Any
import unicodedata

# Supported languages and content kinds
SUPPORTED_LANGS: tuple[str, ...] = ("ru", "be")
SUPPORTED_KINDS: tuple[str, ...] = ("quiz", "crossword")
KIND_DIRS: dict[str, str] = {"quiz": "quizzes", "crossword": "crosswords"}
KIND_EXTENSIONS: dict[str, str] = {"quiz": ".sidquiz", "crossword": ".sidcross"}

# Quiz limits (QuizLimits.cs)
MAX_QUESTIONS_PER_QUIZ = 200
MAX_CHOICES_PER_QUESTION = 32
MIN_ORDER_STEPS = 3
MIN_MATCHING_PAIRS = 3
MAX_MATCHING_PAIRS = 6
MIN_QUESTION_POINTS = 1
MAX_QUESTION_POINTS = 5
DEFAULT_QUESTION_POINTS = 1
MAX_ADDITIONAL_ACCEPTED_ANSWERS = 16
MAX_IMAGE_BYTES = 2 * 1024 * 1024
MAX_IMAGE_EDGE_PIXELS = 4096
MAX_PACKAGE_IMAGE_BYTES = 32 * 1024 * 1024

# Crossword limits (CrosswordLimits.cs)
MAX_CROSSWORD_WORDS = 30
MIN_CROSSWORD_WORD_LENGTH = 2
MAX_CROSSWORD_WORD_LENGTH = 15
MAX_CROSSWORD_CLUE_LENGTH = 200
MAX_CROSSWORD_GRID_SIZE = 20
MAX_CROSSWORD_PACKAGE_BYTES = 2 * 1024 * 1024

# Package format identifiers
QUIZ_PACKAGE_FORMAT = "stepindev.quiz.package"
QUIZ_PACKAGE_VERSION = 2
QUIZ_PACKAGE_ENTRY = "package.json"
QUIZ_IMAGES_PREFIX = "images/"

CROSSWORD_PACKAGE_FORMAT = "stepindev.crossword.package"
CROSSWORD_PACKAGE_VERSION = 1

# Determinism defaults
DEFAULT_EXPORTED_AT = "2026-01-01T00:00:00Z"
DETERMINISTIC_ZIP_DATE_TIME = (2026, 1, 1, 0, 0, 0)

# Enums (exact PascalCase matching System.Text.Json JsonStringEnumConverter)
QUESTION_TYPES: frozenset[str] = frozenset(
    {"SingleChoice", "MultipleChoice", "OpenText", "Order", "Matching"}
)
OPEN_TEXT_MODES: frozenset[str] = frozenset({"Text", "Numeric", "ProgramOutput"})
CROSSWORD_DIRECTIONS_CANONICAL: dict[str, str] = {"across": "Across", "down": "Down"}

# Manifest validation
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
RELEASE_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
PACK_MANIFEST_NAME = "pack.json"
BUNDLES_FILE_NAME = "bundles.json"

# Image magic signatures (QuizImage.cs)
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_JPEG_SIGNATURE = b"\xff\xd8\xff"
_IHDR_TYPE = b"IHDR"


@dataclass(frozen=True)
class PackRef:
    """Discovered source pack directory and its parsed manifest."""

    path: Path
    rel_path: str
    manifest: dict[str, Any]

    @property
    def pack_id(self) -> str:
        return str(self.manifest.get("id", ""))

    @property
    def lang(self) -> str:
        return str(self.manifest.get("lang", ""))

    @property
    def kind(self) -> str:
        return str(self.manifest.get("kind", ""))

    @property
    def folder(self) -> str:
        return str(self.manifest.get("folder", "")).strip()

    @property
    def title(self) -> str:
        return str(self.manifest.get("title", "")).strip()

    @property
    def publish(self) -> bool:
        val = self.manifest.get("publish", True)
        return val if isinstance(val, bool) else True

    def item_files(self) -> list[Path]:
        return sorted(
            p
            for p in self.path.iterdir()
            if p.is_file() and p.suffix == ".json" and p.name != PACK_MANIFEST_NAME
        )


def is_strict_int(value: Any) -> bool:
    """Return True if value is an int and not a bool."""
    return isinstance(value, int) and not isinstance(value, bool)


def is_finite_number(value: Any) -> bool:
    """Return True if value is a finite int/float (and not a bool)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        dec = Decimal(str(value))
    except InvalidOperation:
        return False
    return dec.is_finite()


def compute_sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def inspect_image(data: bytes) -> tuple[str, int, int]:
    """Inspect PNG/JPEG bytes and return (extension, width, height).

    Mirrors QuizImage.cs Inspect/ReadPngDimensions/ReadJpegDimensions.
    Raises ValueError on empty, oversized, unsupported, or unreadable images.
    """
    if len(data) == 0:
        raise ValueError("Изображение пустое.")
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError(f"Изображение больше {MAX_IMAGE_BYTES // (1024 * 1024)} МБ.")

    if data.startswith(_PNG_SIGNATURE):
        width, height = _read_png_dimensions(data)
        ext = "png"
    elif data.startswith(_JPEG_SIGNATURE):
        width, height = _read_jpeg_dimensions(data)
        ext = "jpg"
    else:
        raise ValueError("Поддерживаются только изображения PNG и JPEG.")

    if width > MAX_IMAGE_EDGE_PIXELS or height > MAX_IMAGE_EDGE_PIXELS:
        raise ValueError(
            f"Сторона изображения не больше {MAX_IMAGE_EDGE_PIXELS} пикселей "
            f"(получено {width}x{height})."
        )
    return ext, width, height


def _read_png_dimensions(data: bytes) -> tuple[int, int]:
    # signature (8) + length (4) + "IHDR" (4) + width (4) + height (4)
    if len(data) < 24 or data[12:16] != _IHDR_TYPE:
        raise ValueError("Не удалось прочитать размеры изображения.")
    (chunk_length,) = struct.unpack(">i", data[8:12])
    if chunk_length != 13:
        raise ValueError("Не удалось прочитать размеры изображения.")
    width, height = struct.unpack(">ii", data[16:24])
    if width <= 0 or height <= 0:
        raise ValueError("Не удалось прочитать размеры изображения.")
    return width, height


def _read_jpeg_dimensions(data: bytes) -> tuple[int, int]:
    index = 2
    length = len(data)
    while index + 9 < length:
        if data[index] != 0xFF:
            raise ValueError("Не удалось прочитать размеры изображения.")
        marker = data[index + 1]
        if marker in (0x00, 0x01) or 0xD0 <= marker <= 0xD9:
            index += 2
            continue
        if index + 3 >= length:
            raise ValueError("Не удалось прочитать размеры изображения.")
        (segment_length,) = struct.unpack(">H", data[index + 2 : index + 4])
        if segment_length < 2 or index + 2 + segment_length > length:
            raise ValueError("Не удалось прочитать размеры изображения.")
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            if segment_length < 7:
                raise ValueError("Не удалось прочитать размеры изображения.")
            height, width = struct.unpack(">HH", data[index + 5 : index + 9])
            if width <= 0 or height <= 0:
                raise ValueError("Не удалось прочитать размеры изображения.")
            return width, height
        index += 2 + segment_length
    raise ValueError("Не удалось прочитать размеры изображения.")


def try_parse_number(text: str | None) -> bool:
    """Mirror OpenTextMatcher.TryParseNumber (trimmed, optional sign, '.' or ',')."""
    if text is None:
        return False
    trimmed = text.strip()
    if not trimmed:
        return False

    digits_start = 0
    if trimmed[0] in ("+", "-"):
        digits_start = 1
        while digits_start < len(trimmed) and trimmed[digits_start] == " ":
            digits_start += 1
        if digits_start >= len(trimmed):
            return False

    body = trimmed[digits_start:]
    comma_index = -1
    has_separator = False
    has_digit = False
    for idx, ch in enumerate(body):
        if "0" <= ch <= "9":
            has_digit = True
            continue
        if ch not in (",", ".") or has_separator:
            return False
        has_separator = True
        if ch == ",":
            comma_index = idx

    if not has_digit:
        return False

    digits = (
        f"{body[:comma_index]}.{body[comma_index + 1:]}"
        if comma_index >= 0
        else body
    )
    try:
        parsed = Decimal(digits)
    except InvalidOperation:
        return False
    return parsed.is_finite()


def normalize_open_text_rule(rule: dict[str, Any] | None) -> dict[str, Any] | None:
    """Mirror OpenTextRule.NormalizeForStorage()."""
    if rule is None:
        return None
    mode = rule.get("mode", "Text")
    case_sensitive = bool(rule.get("caseSensitive", False)) if mode == "Text" else False
    ignore_whitespace = (
        bool(rule.get("ignoreWhitespace", False)) if mode == "ProgramOutput" else False
    )
    numeric_tolerance = rule.get("numericTolerance") if mode == "Numeric" else None
    raw_extras = rule.get("additionalAcceptedAnswers")
    extras = list(raw_extras) if raw_extras else None

    is_default = (
        mode == "Text"
        and not case_sensitive
        and not ignore_whitespace
        and numeric_tolerance is None
        and extras is None
    )
    if is_default:
        return None

    normalized: dict[str, Any] = {
        "mode": mode,
        "caseSensitive": case_sensitive,
        "ignoreWhitespace": ignore_whitespace,
    }
    if numeric_tolerance is not None:
        normalized["numericTolerance"] = numeric_tolerance
    if extras is not None:
        normalized["additionalAcceptedAnswers"] = extras
    return normalized


_ANSWER_CHAR_MAP = str.maketrans({
    "–": "-",
    "—": "-",
    "’": "'",
    "ʼ": "'",
    "‘": "'",
    "Á": "A",
    "É": "E",
    "Í": "I",
    "Ó": "O",
    "Ú": "U",
    "Ü": "U",
})


def is_fixed_separator(ch: str) -> bool:
    return ch in ("-", "'")


def is_editable_answer_char(ch: str) -> bool:
    return ch.isalpha() or (ch.isascii() and ch.isdigit())


def is_allowed_answer_char(ch: str) -> bool:
    """Mirror CrosswordText.IsAllowedAnswerChar."""
    return is_editable_answer_char(ch) or is_fixed_separator(ch)


def normalize_crossword_answer(raw: str) -> str:
    """Mirror CrosswordText.NormalizeAnswer."""
    return unicodedata.normalize("NFC", raw.strip()).upper().translate(_ANSWER_CHAR_MAP)


def normalize_crossword_clue(raw: str) -> str:
    """Mirror CrosswordText.NormalizeClue (strips Unicode format chars Cf)."""
    trimmed = raw.strip()
    if not trimmed:
        return ""
    return "".join(
        ch for ch in trimmed if unicodedata.category(ch) != "Cf"
    ).strip()


def normalize_crossword_direction(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    return CROSSWORD_DIRECTIONS_CANONICAL.get(raw.strip().lower())


def load_json_object(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("Корневой элемент JSON должен быть объектом.")
    return data


def discover_packs(repo_root: Path) -> tuple[list[PackRef], list[str]]:
    """Discover all pack.json files under ru/ and be/ in deterministic sorted order."""
    packs: list[PackRef] = []
    errors: list[str] = []
    for lang in SUPPORTED_LANGS:
        lang_dir = repo_root / lang
        if not lang_dir.is_dir():
            continue
        for manifest_path in sorted(lang_dir.rglob(PACK_MANIFEST_NAME)):
            pack_dir = manifest_path.parent
            rel_path = pack_dir.relative_to(repo_root).as_posix()
            try:
                manifest = load_json_object(manifest_path)
            except (OSError, ValueError) as exc:
                errors.append(f"{rel_path}/{PACK_MANIFEST_NAME}: {exc}")
                continue
            packs.append(PackRef(path=pack_dir, rel_path=rel_path, manifest=manifest))
    return packs, errors


def load_bundles(repo_root: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """Load bundles.json if present."""
    bundles_path = repo_root / BUNDLES_FILE_NAME
    if not bundles_path.exists():
        return [], []
    try:
        data = load_json_object(bundles_path)
    except (OSError, ValueError) as exc:
        return [], [f"{BUNDLES_FILE_NAME}: {exc}"]
    bundles = data.get("bundles")
    if not isinstance(bundles, list):
        return [], [f"{BUNDLES_FILE_NAME}: поле 'bundles' должно быть массивом."]
    return bundles, []


def slugify_title(title: str) -> str:
    """Create a readable ASCII/Cyrillic-safe filename slug from a title."""
    cleaned = re.sub(r"[^\w\s-]", "", title.strip().lower(), flags=re.UNICODE)
    cleaned = re.sub(r"[\s_]+", "-", cleaned).strip("-")
    return cleaned or "item"


def json_dumps_canonical(obj: Any) -> str:
    """Deterministic UTF-8 JSON formatting with 2-space indent and trailing LF."""
    return json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
