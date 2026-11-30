"""The ci workflow gates every push to a protected branch, even when pushes come quickly.

The gate on a push measures ``github.event.before...HEAD``: only what that push added.
If a later push to the same branch cancels the earlier run, the earlier push's files are
never gated by anyone, and the branch goes green on the later run alone. A pull request
does not have that gap, because its baseline is the base branch, so a newer run of the
same pull request covers everything the cancelled one would have.

These tests read the workflow file rather than trusting its comments.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"


def load_workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def test_a_push_run_is_never_cancelled_by_a_later_push() -> None:
    concurrency = load_workflow().get("concurrency") or {}
    cancel = concurrency.get("cancel-in-progress", False)

    # Either off, or an expression that is true only for pull requests.
    if isinstance(cancel, bool):
        assert cancel is False
    else:
        assert cancel.replace(" ", "") == "${{github.event_name=='pull_request'}}"


#: The whole group, spaces removed: per workflow and ref, then a fixed word for a pull
#: request (its runs share the group) and the push's own commit or run otherwise.
_ISOLATING_GROUP = re.compile(
    r"ci-\$\{\{github\.workflow\}\}-\$\{\{github\.ref\}\}-"
    r"\$\{\{github\.event_name=='pull_request'&&'[A-Za-z]+'\|\|github\.(?:sha|run_id)\}\}"
)


def _group_isolates_pushes(group: str) -> bool:
    return _ISOLATING_GROUP.fullmatch(group.replace(" ", "")) is not None


@pytest.mark.parametrize(
    "group",
    [
        # The pull request side varies by commit too, so its runs stop sharing a group.
        "ci-${{ github.workflow }}-${{ github.ref }}-"
        "${{ github.event_name == 'pull_request' && github.sha || github.sha }}",
        # Every push to the branch shares one group.
        "ci-${{ github.workflow }}-${{ github.ref }}-"
        "${{ github.event_name == 'pull_request' && 'pr' || 'push' }}",
        # Not per branch.
        "ci-${{ github.workflow }}-"
        "${{ github.event_name == 'pull_request' && 'pr' || github.sha }}",
    ],
    ids=["pr-by-commit", "pushes-shared", "no-ref"],
)
def test_the_group_check_rejects_a_group_that_does_not_isolate_pushes(group: str) -> None:
    assert not _group_isolates_pushes(group)


def test_each_push_has_a_concurrency_group_of_its_own() -> None:
    """Turning cancel-in-progress off is not enough on its own. In a shared group, a
    run that arrives while another is running waits as pending, and the next arrival
    replaces the pending one whatever cancel-in-progress says -- so of three quick
    pushes, the middle one would never be gated. A push therefore gets a group no other
    push shares, while a pull request's runs keep sharing one so a newer run can
    replace an older one."""
    concurrency = load_workflow().get("concurrency")
    # No concurrency at all puts runs in no group, so none waits or is replaced.
    if not concurrency:
        return
    group = str(concurrency["group"] if isinstance(concurrency, dict) else concurrency)
    assert _group_isolates_pushes(group), group


def test_the_gate_job_has_no_concurrency_of_its_own_that_cancels() -> None:
    gate = load_workflow()["jobs"]["gate"]
    concurrency = gate.get("concurrency") or {}
    assert concurrency.get("cancel-in-progress") in (None, False)
