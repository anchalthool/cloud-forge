"""Turn a raw LLM reply into a clean template string."""

from __future__ import annotations

import re
from typing import Any

# ```lang\n ... ```  (the language tag is optional)
_FENCE = re.compile(r"```[ \t]*([A-Za-z0-9_+-]*)[ \t]*\r?\n(.*?)```", re.DOTALL)
_OPEN_FENCE = re.compile(r"^\s*```[ \t]*[A-Za-z0-9_+-]*[ \t]*\r?\n")

LANGS = {
    "terraform": ("hcl", "terraform", "tf"),
    "cloudformation": ("yaml", "yml", "cloudformation"),
}


def content_to_text(content: Any) -> str:
    """LangChain message content may be a str or a list of parts."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and part.get("type", "text") == "text":
                parts.append(str(part.get("text", "")))
        return "".join(parts)
    return str(content)


def extract_code(text: str, template_type: str) -> str:
    """Return the template from an LLM reply.

    * If the reply contains fenced blocks, prefer one tagged with the expected
      language, else the longest block. Prose around the fences is dropped.
    * If the reply has an opening fence that was never closed (truncated
      output), strip just the opening fence.
    * Otherwise return the text as-is.

    This replaces the old chain of `.replace("```yaml", "")...` calls, which
    left surrounding prose in the file and missed tags like ```yml or ```json.
    """
    preferred = LANGS.get(template_type, ())
    blocks = _FENCE.findall(text)
    if blocks:
        for lang, body in blocks:
            if lang.lower() in preferred:
                return body.strip() + "\n"
        return max(blocks, key=lambda b: len(b[1]))[1].strip() + "\n"

    stripped = _OPEN_FENCE.sub("", text, count=1)
    stripped = re.sub(r"```\s*$", "", stripped)
    return stripped.strip() + "\n"
