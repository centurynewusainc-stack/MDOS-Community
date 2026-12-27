"""Structure-aware parsing and chunking for Markdown and plain text.

The parser intentionally has no AI or third-party dependency.  It preserves
source line positions and heading paths so every retrieved passage can be
traced back to the original document.
"""

from __future__ import annotations

from dataclasses import dataclass
import re


HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
FENCE_RE = re.compile(r"^\s*(```+|~~~+)")
LIST_RE = re.compile(r"^\s*(?:[-+*]|\d+[.)])\s+")


@dataclass(frozen=True)
class Block:
    kind: str
    text: str
    line_start: int
    line_end: int
    heading_path: tuple[str, ...]


def _is_table_separator(line: str) -> bool:
    cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
    return bool(cells) and all(re.fullmatch(r":?-{3,}:?", cell or "") for cell in cells)


def parse_markdown(text: str) -> list[Block]:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    blocks: list[Block] = []
    headings: list[str] = []
    index = 0

    def add(kind: str, start: int, end: int, content: str, path: tuple[str, ...] | None = None):
        if content.strip():
            blocks.append(Block(kind, content.rstrip(), start + 1, end + 1, path or tuple(headings)))

    if len(lines) >= 2 and lines[0].strip() == "---":
        closing = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
        if closing is not None:
            add("frontmatter", 0, closing, "\n".join(lines[: closing + 1]), ())
            index = closing + 1

    while index < len(lines):
        line = lines[index]
        if not line.strip():
            index += 1
            continue

        heading = HEADING_RE.match(line)
        if heading:
            level = len(heading.group(1))
            title = heading.group(2).strip().rstrip("#").strip()
            headings = headings[: level - 1]
            while len(headings) < level - 1:
                headings.append("")
            headings.append(title)
            add("heading", index, index, line, tuple(part for part in headings if part))
            index += 1
            continue

        fence = FENCE_RE.match(line)
        if fence:
            start = index
            marker = fence.group(1)[0]
            marker_len = len(fence.group(1))
            index += 1
            while index < len(lines):
                closing = lines[index].lstrip()
                if closing.startswith(marker * marker_len):
                    index += 1
                    break
                index += 1
            add("code", start, index - 1, "\n".join(lines[start:index]))
            continue

        if index + 1 < len(lines) and "|" in line and _is_table_separator(lines[index + 1]):
            start = index
            index += 2
            while index < len(lines) and "|" in lines[index] and lines[index].strip():
                index += 1
            add("table", start, index - 1, "\n".join(lines[start:index]))
            continue

        if LIST_RE.match(line):
            start = index
            index += 1
            while index < len(lines) and (LIST_RE.match(lines[index]) or lines[index].startswith(("  ", "\t"))):
                index += 1
            add("list", start, index - 1, "\n".join(lines[start:index]))
            continue

        start = index
        index += 1
        while index < len(lines):
            candidate = lines[index]
            if not candidate.strip() or HEADING_RE.match(candidate) or FENCE_RE.match(candidate) or LIST_RE.match(candidate):
                break
            if index + 1 < len(lines) and "|" in candidate and _is_table_separator(lines[index + 1]):
                break
            index += 1
        add("paragraph", start, index - 1, "\n".join(lines[start:index]))

    return blocks


def _split_oversized_block(block: Block, max_chars: int) -> list[Block]:
    if len(block.text) <= max_chars or block.kind in {"code", "table", "frontmatter"}:
        return [block]
    pieces: list[Block] = []
    remaining = block.text
    while len(remaining) > max_chars:
        cut = max(
            remaining.rfind("。", 0, max_chars),
            remaining.rfind("！", 0, max_chars),
            remaining.rfind("？", 0, max_chars),
            remaining.rfind(". ", 0, max_chars),
            remaining.rfind("\n", 0, max_chars),
        )
        if cut < max_chars // 2:
            cut = max_chars
        else:
            cut += 1
        piece, remaining = remaining[:cut].strip(), remaining[cut:].strip()
        if piece:
            pieces.append(Block(block.kind, piece, block.line_start, block.line_end, block.heading_path))
    if remaining:
        pieces.append(Block(block.kind, remaining, block.line_start, block.line_end, block.heading_path))
    return pieces


def chunk_document(text: str, *, file_type: str = "md", target_chars: int = 1200, max_chars: int = 1800) -> list[dict]:
    if not text.strip():
        return []
    blocks = parse_markdown(text) if file_type.lower().lstrip(".") == "md" else [
        Block("paragraph", part.strip(), 1, text.count("\n") + 1, ())
        for part in re.split(r"\n\s*\n", text)
        if part.strip()
    ]
    expanded = [piece for block in blocks for piece in _split_oversized_block(block, max_chars)]
    chunks: list[dict] = []
    current: list[Block] = []
    current_size = 0

    def flush():
        nonlocal current, current_size
        if not current:
            return
        content = "\n\n".join(block.text for block in current).strip()
        heading_path = next((block.heading_path for block in reversed(current) if block.heading_path), ())
        chunks.append({
            "index": len(chunks),
            "content": content,
            "heading": " / ".join(heading_path),
            "heading_path": list(heading_path),
            "line_start": min(block.line_start for block in current),
            "line_end": max(block.line_end for block in current),
            "block_types": list(dict.fromkeys(block.kind for block in current)),
            "token_count": max(1, len(re.findall(r"[\w\u4e00-\u9fff]", content)) // 2),
        })
        current = []
        current_size = 0

    for block in expanded:
        added_size = len(block.text) + (2 if current else 0)
        if current and (current_size + added_size > max_chars or (current_size >= target_chars and block.kind == "heading")):
            flush()
        current.append(block)
        current_size += added_size
        if block.kind in {"code", "table"} and current_size >= target_chars:
            flush()
    flush()
    return chunks
