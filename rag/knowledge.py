"""Load the knowledge base (knowledge/**/*.md) into chunks.

Each file starts with YAML front matter:

    ---
    kind: policy | example
    template_type: terraform | cloudformation | any
    services: [s3, iam]       # examples only, used for retrieval
    title: Human readable title
    ---

Chunking is structural, not by character count:
* policy files  -> one chunk per `## ` section (one rule per chunk)
* example files -> the whole file is one chunk (a half example is useless)

Chunk IDs are a hash of the file path plus section title, so re-ingesting
is idempotent.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

_FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)
_SECTION = re.compile(r"^##\s+(.+)$", re.MULTILINE)


@dataclass(frozen=True)
class Chunk:
    id: str
    kind: str                # "policy" | "example"
    template_type: str       # "terraform" | "cloudformation" | "any"
    title: str
    text: str
    source: str              # relative path of the file
    services: tuple[str, ...] = field(default_factory=tuple)

    def metadata(self) -> dict[str, str]:
        # Chroma metadata values must be scalars.
        return {
            "kind": self.kind,
            "template_type": self.template_type,
            "title": self.title,
            "source": self.source,
            "services": ",".join(self.services),
        }

    def applies_to(self, template_type: str) -> bool:
        return self.template_type in (template_type, "any")


def _chunk_id(source: str, title: str) -> str:
    return hashlib.sha256(f"{source}#{title}".encode()).hexdigest()[:16]


def parse_file(path: Path, root: Path) -> list[Chunk]:
    raw = path.read_text(encoding="utf-8")
    match = _FRONT_MATTER.match(raw)
    if not match:
        raise ValueError(f"{path}: missing YAML front matter")
    meta = yaml.safe_load(match.group(1)) or {}
    body = raw[match.end():].strip()

    kind = meta.get("kind")
    template_type = meta.get("template_type", "any")
    if kind not in {"policy", "example"}:
        raise ValueError(f"{path}: kind must be 'policy' or 'example'")
    if template_type not in {"terraform", "cloudformation", "any"}:
        raise ValueError(f"{path}: invalid template_type {template_type!r}")

    source = str(path.relative_to(root))
    title = str(meta.get("title") or path.stem)
    services = tuple(str(s).lower() for s in meta.get("services", []) or [])

    if kind == "example":
        return [Chunk(_chunk_id(source, title), kind, template_type, title,
                      f"### {title}\n{body}", source, services)]

    chunks = []
    sections = list(_SECTION.finditer(body))
    for i, sec in enumerate(sections):
        end = sections[i + 1].start() if i + 1 < len(sections) else len(body)
        section_title = sec.group(1).strip()
        text = body[sec.end():end].strip()
        chunks.append(Chunk(_chunk_id(source, section_title), kind, template_type,
                            section_title, f"{section_title}: {text}", source, services))
    return chunks


def load_knowledge(root: Path) -> list[Chunk]:
    chunks: list[Chunk] = []
    for path in sorted(root.rglob("*.md")):
        chunks.extend(parse_file(path, root))
    ids = [c.id for c in chunks]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate chunk ids: section titles must be unique per file")
    return chunks
