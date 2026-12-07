"""The published guide claims its rule index comes from the registry.

Nothing enforced that, so the index was free to go stale the moment a rule was
added - and a compliance tool whose published rule list is missing a rule is
exactly the kind of quiet drift this project keeps arguing against. These
tests make the claim checkable.
"""

from __future__ import annotations

import html
from pathlib import Path

import pytest

from ecoepr.engine.registry import RULES

GUIDE = Path(__file__).resolve().parents[1] / "docs" / "guide" / "index.html"


@pytest.fixture(scope="module")
def guide() -> str:
    if not GUIDE.is_file():
        pytest.skip("published guide is not in this checkout")
    return GUIDE.read_text(encoding="utf-8")


@pytest.mark.parametrize("code", sorted(RULES))
def test_every_rule_code_appears_in_the_published_guide(code, guide):
    assert code in guide, (
        f"{code} is in the registry but not in docs/guide/index.html - "
        "regenerate the rule index before publishing"
    )


@pytest.mark.parametrize("code", sorted(RULES))
def test_the_guide_carries_each_rule_s_own_wording(code, guide):
    """Not just the code: the description and the fix, as the registry words
    them. A guide that paraphrases is a second source of truth."""
    spec = RULES[code]
    assert html.escape(spec.description) in guide, f"{code} description drifted"
    assert html.escape(spec.suggested_fix) in guide, f"{code} fix drifted"


def test_the_guide_lists_no_rule_the_registry_has_dropped():
    text = GUIDE.read_text(encoding="utf-8") if GUIDE.is_file() else ""
    if not text:
        pytest.skip("published guide is not in this checkout")
    import re

    listed = set(re.findall(r'<td class="mono">(R\d+_[A-Z0-9_]+)', text))
    assert listed <= set(RULES), f"guide lists retired codes: {listed - set(RULES)}"


# --- The numbers printed on the pages ------------------------------------

DOCS = Path(__file__).resolve().parents[1] / "docs"

#: Where each published page states the test count, and how it is written
#: there. One pattern per page, so a stray number elsewhere on the page - the
#: MVP page ships raw discharge CSV - cannot satisfy the check.
COUNT_ON_PAGE = {
    "index.html": r"(\d+) tests",
    "guide/index.html": r"(\d+) tests",
    "mvp/index.html": r'class="k">Tests</div><div class="v">(\d+)<',
}


@pytest.mark.parametrize("page,pattern", sorted(COUNT_ON_PAGE.items()))
def test_the_published_test_count_is_the_real_one(page, pattern, request):
    """The pages print a test count as evidence. An evidence number nobody
    checks drifts, and then it is worse than no number at all."""
    import re

    import conftest

    collected = request.config.stash.get(conftest.COLLECTED, None)
    if not request.config.stash.get(conftest.WHOLE_SUITE, False):
        pytest.skip("only a whole-suite run knows how many tests there are")

    path = DOCS / page
    if not path.is_file():
        pytest.skip(f"{page} is not in this checkout")
    found = re.findall(pattern, path.read_text(encoding="utf-8"))
    assert found, f"{page} no longer states a test count where this test looks"
    for stated in found:
        assert int(stated) == collected, (
            f"docs/{page} says {stated} tests; this run collected {collected}"
        )
