"""Prompt files in app/prompts/: loading, checks, rendering and the cache key."""
import hashlib
import shutil

import pytest

from app import prompts
from app.dto.models import ArticleDTO
from app.services import verdict_cache

# sha256 (first 16 hex) of the rendered prompts for article() below.
DESCRIBE_SHA = "3f96f06fe04f8cf3"
VERIFY_SHA = "606e6ed6adf8f86f"
SUPER_SHA = "3e08d3a52d6cf64b"

def article(**overrides):
    data = dict(title="Viola", paragraph="The viola is a string instrument.", source_url="s", image_url="u",
                fields={"classification": "Bowed   string"})
    return ArticleDTO(**(data | overrides))


def test_every_prompt_file_loads_with_its_placeholders():
    for name in prompts.PLACEHOLDERS:
        prompts._load(name)  # raises if missing or wrong


def test_verify_prompt_fills_every_placeholder():
    text = prompts.verify_prompt(article(), max_reason_words=50)
    assert "Title: Viola" in text and "The viola is a string instrument." in text
    assert "- classification: Bowed string" in text  # whitespace in values collapsed
    assert "at most 50 words" in text
    assert "$" not in text


def test_no_infobox_fields_says_so():
    assert prompts.NO_FIELDS in prompts.verify_prompt(article(fields={}), max_reason_words=50)


def test_wikipedia_text_is_inserted_as_plain_text():
    odd = article(title="A $title {x}", paragraph="Costs $5 or ${price}.", fields={"$k": "{v}"})
    text = prompts.verify_prompt(odd, max_reason_words=50)
    assert "Title: A $title {x}" in text and "Costs $5 or ${price}." in text and "- $k: {v}" in text


def test_independent_description_only_in_super_mode():
    standard = prompts.verify_prompt(article(), max_reason_words=50)
    super_mode = prompts.verify_prompt(article(), max_reason_words=50, blind_description='A "violin" for $5.')
    assert "Independent description" not in standard
    assert "WITHOUT seeing the article" in super_mode and '"A "violin" for $5."' in super_mode


def test_describe_prompt_never_mentions_the_article():
    text = prompts.describe_prompt()
    assert "Describe what this image shows" in text and "$" not in text


def test_prompt_text_is_unchanged():
    """The prompts evaluated on 2026-11-24 (spec SRCH-06, SRCH-15). If you change
    a prompt on purpose: re-run scripts/model_compare.py, record the result in
    the spec, then update these hashes."""
    def sha(text):
        return hashlib.sha256(text.encode()).hexdigest()[:16]
    assert sha(prompts.describe_prompt()) == DESCRIBE_SHA
    assert sha(prompts.verify_prompt(article(), max_reason_words=50)) == VERIFY_SHA
    assert sha(prompts.verify_prompt(article(), max_reason_words=50, blind_description="B")) == SUPER_SHA


@pytest.mark.parametrize("content, problem", [
    ("Title: $title only", "placeholders"),       # missing placeholders
    ("$title $paragraph $fields $independent_view $max_reason_words $extra", "placeholders"),
    ("costs 5$ $title", "malformed"),              # a bare $ must be written $$
])
def test_bad_prompt_file_is_rejected(tmp_path, content, problem):
    (tmp_path / "verify.txt").write_text(content)
    with pytest.raises(RuntimeError, match=problem):
        prompts._load("verify.txt", tmp_path)


def test_missing_prompt_file_is_rejected(tmp_path):
    with pytest.raises(RuntimeError, match="missing"):
        prompts._load("verify.txt", tmp_path)


def test_changing_a_prompt_file_changes_the_cache_key(tmp_path):
    copy = tmp_path / "prompts"
    shutil.copytree(prompts.PROMPT_DIR, copy)
    assert verdict_cache._source_hash(copy) == verdict_cache._source_hash()
    (copy / "verify.txt").write_text((copy / "verify.txt").read_text() + "Be careful.\n")
    assert verdict_cache._source_hash(copy) != verdict_cache._source_hash()
