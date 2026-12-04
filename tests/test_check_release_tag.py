"""The release tag check: only policyextract-v plus the library version passes."""

from __future__ import annotations

import pytest

import policyextract
from scripts import check_release_tag


def test_the_tag_naming_the_library_version_passes(capsys: pytest.CaptureFixture[str]) -> None:
    tag = f"policyextract-v{policyextract.__version__}"
    assert check_release_tag.expected_tag() == tag
    assert check_release_tag.main([tag]) == 0
    assert tag in capsys.readouterr().out


@pytest.mark.parametrize(
    "tag",
    [
        "policyextract-v9.9.9",
        f"v{policyextract.__version__}",
        f"policyextract-{policyextract.__version__}",
        f"policyextract-v{policyextract.__version__}rc1",
        f"policyextract-v{policyextract.__version__}.0",
        "",
    ],
)
def test_any_other_tag_is_refused(tag: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert check_release_tag.main([tag]) == 1
    assert "does not name the library version" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [[], ["policyextract-v0.1.0", "extra"]])
def test_the_tag_is_required_once(argv: list[str]) -> None:
    assert check_release_tag.main(argv) == 2
