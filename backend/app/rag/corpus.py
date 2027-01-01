"""Load the synthetic bilingual policy corpus and split it into cited chunks."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

DEFAULT_CORPUS_DIR = Path(__file__).resolve().parent / "corpus"
ALLOWED_LANGS = ("en", "fa")
MAX_SECTION_WORDS = 220
OVERLAP_WORDS = 30

_SECTION_RE = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)
_ANCHOR_RE = re.compile(r"^(.*?)\s*\{#([a-z0-9-]+)\}\s*$")
_BLANK_LINES_RE = re.compile(r"\n\s*\n")


@dataclass(frozen=True)
class PolicyChunk:
    chunk_id: str
    policy_key: str
    policy_title: str
    lang: str
    version: str
    effective_from: date
    synthetic: bool
    section_id: str
    section_title: str
    text: str
    source_path: str

    @property
    def embedding_text(self) -> str:
        return f"{self.policy_title}\n{self.section_title}\n{self.text}"


def _parse_front_matter(raw: str) -> tuple[dict[str, Any], str]:
    lines = raw.lstrip("\ufeff").splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("policy document must start with YAML front matter")
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        raise ValueError("unterminated YAML front matter")
    meta: dict[str, Any] = {}
    for line in lines[1:end]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if ":" not in line:
            raise ValueError(f"invalid front matter line: {line!r}")
        key, value = line.split(":", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if value.lower() in ("true", "false"):
            meta[key.strip()] = value.lower() == "true"
        else:
            meta[key.strip()] = value
    return meta, "\n".join(lines[end + 1 :])


def _as_date(value: Any) -> date:
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def _split_text(text: str, max_words: int = MAX_SECTION_WORDS, overlap_words: int = OVERLAP_WORDS) -> list[str]:
    """Split long section text on paragraph boundaries with a small overlap."""
    text = text.strip()
    if not text:
        return []
    if len(text.split()) <= max_words:
        return [text]

    units: list[str] = []
    for paragraph in _BLANK_LINES_RE.split(text):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        words = paragraph.split()
        if len(words) <= max_words:
            units.append(paragraph)
            continue
        step = max(1, max_words - overlap_words)
        for start in range(0, len(words), step):
            part = " ".join(words[start : start + max_words])
            units.append(part)
            if start + max_words >= len(words):
                break

    parts: list[str] = []
    current: list[str] = []
    for unit in units:
        candidate = "\n\n".join(current + [unit])
        if current and len(candidate.split()) > max_words:
            parts.append("\n\n".join(current))
            tail = " ".join("\n\n".join(current).split()[-overlap_words:]) if overlap_words else ""
            current = [tail, unit] if tail else [unit]
        else:
            current.append(unit)
    if current:
        parts.append("\n\n".join(current))
    return parts


def _parse_sections(body: str, source: str) -> list[tuple[str, str, str]]:
    matches = list(_SECTION_RE.finditer(body))
    if not matches:
        raise ValueError(f"{source}: no '## section' headings found")
    sections: list[tuple[str, str, str]] = []
    for i, match in enumerate(matches):
        heading = match.group(1).strip()
        anchor = _ANCHOR_RE.match(heading)
        if not anchor:
            raise ValueError(f"{source}: section heading must end with {{#slug}}: {heading!r}")
        title, slug = anchor.group(1).strip(), anchor.group(2)
        start = match.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(body)
        text = body[start:end].strip()
        if not text:
            raise ValueError(f"{source}: empty section {title!r}")
        sections.append((slug, title, text))
    return sections


def chunk_document(path: Path, *, corpus_root: Path | None = None) -> list[PolicyChunk]:
    raw = path.read_text(encoding="utf-8-sig")
    meta, body = _parse_front_matter(raw)
    required = ("policy_key", "title", "lang", "version", "effective_from", "synthetic")
    missing = [key for key in required if key not in meta]
    if missing:
        raise ValueError(f"{path}: missing front matter fields: {missing}")
    lang = str(meta["lang"]).lower()
    if lang not in ALLOWED_LANGS:
        raise ValueError(f"{path}: unsupported lang {lang!r}")
    policy_key = str(meta["policy_key"])
    version = str(meta["version"])
    effective_from = _as_date(meta["effective_from"])
    synthetic = bool(meta["synthetic"])
    source_path = path.relative_to(corpus_root).as_posix() if corpus_root else path.name

    chunks: list[PolicyChunk] = []
    for section_id, section_title, section_text in _parse_sections(body, source_path):
        parts = _split_text(section_text)
        for index, part in enumerate(parts, start=1):
            suffix = f"#p{index}" if len(parts) > 1 else ""
            chunk_id = f"{policy_key}-{lang}#v{version}#{section_id}{suffix}"
            chunks.append(
                PolicyChunk(
                    chunk_id=chunk_id,
                    policy_key=policy_key,
                    policy_title=str(meta["title"]),
                    lang=lang,
                    version=version,
                    effective_from=effective_from,
                    synthetic=synthetic,
                    section_id=section_id,
                    section_title=section_title,
                    text=part,
                    source_path=source_path,
                )
            )
    return chunks


def load_corpus(corpus_dir: Path | None = None) -> list[PolicyChunk]:
    """Load every Markdown policy pair under ``corpus_dir`` deterministically."""
    root = Path(corpus_dir) if corpus_dir else DEFAULT_CORPUS_DIR
    if not root.is_dir():
        raise FileNotFoundError(f"policy corpus directory not found: {root}")
    chunks: list[PolicyChunk] = []
    seen: set[str] = set()
    for path in sorted(root.rglob("*.md")):
        for chunk in chunk_document(path, corpus_root=root):
            if chunk.chunk_id in seen:
                raise ValueError(f"duplicate chunk_id: {chunk.chunk_id}")
            seen.add(chunk.chunk_id)
            chunks.append(chunk)
    if not chunks:
        raise ValueError(f"no policy documents found under {root}")
    return chunks
