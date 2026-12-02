"""Build bounded group context from AstrBot's platform history and recall."""
import re


HISTORY_LIMIT = 20
HISTORY_BUDGET = 2200
MEMORY_ENTRY_LIMIT = 3
MEMORY_ENTRY_BUDGET = 500
MEMORY_BLOCK = re.compile(r"<RAG-Faiss-Memory>(.*?)</RAG-Faiss-Memory>", re.S)
ENTRY = re.compile(r"(?m)^记忆 #\d+ / Memory #\d+\b")


def group_history(rows, before_id):
    if not isinstance(before_id, int):
        return []
    recent = []
    remaining = HISTORY_BUDGET
    for row in reversed(rows):
        row_id = row.id
        if not isinstance(row_id, int) or row_id >= before_id:
            continue
        content = row.content
        if not isinstance(content, dict) or content.get("type") not in {"user", "bot"}:
            continue
        parts = content.get("message")
        if not isinstance(parts, list):
            continue
        body = "".join(str(part.get("text") or "") for part in parts
                       if isinstance(part, dict) and part.get("type") == "plain").strip()
        if not body:
            continue
        recent.append({
            "id": row_id,
            "speaker": str(row.sender_name or "群友")[:36],
            "role": content["type"],
            "text": body[:min(420, remaining)],
        })
        remaining -= len(recent[-1]["text"])
        if not remaining or len(recent) == HISTORY_LIMIT:
            break
    return list(reversed(recent))


def separate_memory(system, parts):
    recall = []
    for text in (system, *parts):
        for block in MEMORY_BLOCK.finditer(text):
            starts = [match.start() for match in ENTRY.finditer(block[1])]
            for start, end in zip(starts, starts[1:] + [len(block[1])]):
                entry = block[1][start:end].strip()[:MEMORY_ENTRY_BUDGET]
                if entry not in recall:
                    recall.append(entry)
                if len(recall) == MEMORY_ENTRY_LIMIT:
                    return MEMORY_BLOCK.sub("", system), recall
    return MEMORY_BLOCK.sub("", system), recall


def extras_text(parts):
    return [str(part.get("text") or "") if isinstance(part, dict) else str(getattr(part, "text", "") or "")
            for part in parts or ()]


def remaining_context(parts):
    return "\n".join(text for part in parts if (text := MEMORY_BLOCK.sub("", part).strip()))[:1200]
