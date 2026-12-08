"""The Gemini prompts, kept as text files next to this module so they are easy
to read, review and change without touching the code.

Files (string.Template syntax: $name is a placeholder, $$ is a literal "$"):
  describe.txt          Super mode call 1, the image only (no placeholders)
  verify.txt            the verdict call, both modes
  independent_view.txt  added to verify.txt in Super mode

Every file is checked when the app starts: a missing file or a wrong
placeholder stops the app instead of failing a search later.

Changing a prompt changes Gemini's verdicts: re-run scripts/model_compare.py
and record the result in the spec. The verdict cache hashes these files
(fingerprint()), so a change never reuses verdicts from the old prompt.

Rendering keeps the exact text the prompts were evaluated with (2026-11-24):
the leading newline, and the verdict prompt's 4-space indent.
"""
import hashlib
import textwrap
from pathlib import Path
from string import Template

from app.dto.models import ArticleDTO

PROMPT_DIR = Path(__file__).resolve().parent

# File name -> the placeholders it must contain, no more and no fewer.
PLACEHOLDERS = {
    "describe.txt": set(),
    "verify.txt": {"title", "paragraph", "fields", "independent_view", "max_reason_words"},
    "independent_view.txt": {"blind_description"},
}

NO_FIELDS = "No infobox details available."
_INDENT = "    "


def _load(name: str, directory: Path = PROMPT_DIR) -> Template:
    path = directory / name
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RuntimeError(f"Prompt file missing or unreadable: {path}") from exc
    template = Template(text)
    if not template.is_valid():
        raise RuntimeError(f"Prompt file {name} has a malformed placeholder (use $$ for a literal $)")
    found = set(template.get_identifiers())
    if found != PLACEHOLDERS[name]:
        raise RuntimeError(
            f"Prompt file {name} placeholders {sorted(found)} != expected {sorted(PLACEHOLDERS[name])}"
        )
    return template


def fingerprint(directory: Path = PROMPT_DIR) -> str:
    """sha256 over every prompt file's name and bytes (part of the verdict cache key)."""
    digest = hashlib.sha256()
    for name in sorted(PLACEHOLDERS):
        digest.update(name.encode())
        digest.update((directory / name).read_bytes())
    return digest.hexdigest()


_DESCRIBE = _load("describe.txt")
# Indent before filling in, so multi-line article text is inserted as is.
_VERIFY = Template("\n" + textwrap.indent(_load("verify.txt").template, _INDENT) + _INDENT)
_INDEPENDENT_VIEW = _load("independent_view.txt")


def describe_prompt() -> str:
    """Super mode call 1: describe the image without the article."""
    return "\n" + _DESCRIBE.substitute()


def verify_prompt(article: ArticleDTO, *, max_reason_words: int,
                  blind_description: str | None = None) -> str:
    """The verdict prompt; with blind_description, the Super mode version."""
    # Values are inserted as plain text: "$" or "{}" in Wikipedia text is never read as a placeholder.
    fields = "\n".join(f"- {key}: {' '.join(value.split())}" for key, value in article.fields.items())
    independent_view = (
        _INDEPENDENT_VIEW.substitute(blind_description=blind_description) if blind_description else ""
    )
    return _VERIFY.substitute(
        title=article.title,
        paragraph=article.paragraph,
        fields=fields or NO_FIELDS,
        independent_view=independent_view,
        max_reason_words=max_reason_words,
    )
