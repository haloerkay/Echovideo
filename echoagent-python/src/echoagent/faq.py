"""Load the administrator's business FAQ once, before accepting work."""

import hashlib
import json
import re
from pathlib import Path
from types import MappingProxyType

MAX_BYTES = 1 << 20


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def _text(value, limit):
    if (
        not isinstance(value, str)
        or not value.strip()
        or "\0" in value
        or len(value.encode("utf-16-le")) > 2 * limit
    ):
        raise ValueError
    return value


def _entries(raw):
    rows = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique)
    if not isinstance(rows, list) or not rows:
        raise ValueError
    ids = set()
    entries = {}
    for row in rows:
        if not isinstance(row, dict) or row.keys() != {"id", "version", "questions", "text"}:
            raise ValueError
        identifier = _text(row["id"], 80)
        version = _text(row["version"], 40)
        text = _text(row["text"], 8000)
        questions = row["questions"]
        if (
            identifier in ids
            or not re.fullmatch(r"[a-zA-Z0-9_.-]+", identifier)
            or not re.fullmatch(r"[a-zA-Z0-9_.-]+", version)
            or not isinstance(questions, list)
            or not questions
        ):
            raise ValueError
        ids.add(identifier)
        for question in questions:
            key = _text(question, 2000).strip()
            if key in entries:
                raise ValueError
            entries[key] = (identifier, version, text)
    return MappingProxyType(entries)


def load(path):
    try:
        source = Path(path)
        if not source.is_file():
            raise ValueError
        with source.open("rb") as file:
            raw = file.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError
        return _entries(raw), hashlib.sha256(raw).hexdigest()
    except (OSError, ValueError, TypeError, RecursionError):
        raise ValueError("Invalid ECHO_FAQ_FILE") from None
