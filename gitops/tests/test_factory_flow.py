import json
import sys
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2]), *sys.path]):
    from scripts.factory import flow


MODEL = "products/pump-leak/model.yaml"
NEW = "ml-platform/src/data/sensors.py"
BODY = (
    "### Objetivo\n\nDetectar fugas\n\n"
    f"### Archivos editables\n\n{MODEL}\n{NEW}\n\n"
    "### Criterios de aceptación\n\nRechazar baja sensibilidad\n\n"
    "### Verificación\n\nmake test-products\n"
)
ORIGINAL = "min_recall: 0.6\nmin_precision: 0.6\n"
EDIT = {"path": MODEL, "old": "min_recall: 0.6", "new": "min_recall: 0.8"}
CREATE = {"path": NEW, "old": "", "new": "LIMIT = 2\n"}


def test_parse_github_issue_form() -> None:
    assert flow.parse_spec(BODY.replace("\n", "\r\n")) == {
        "objective": "Detectar fugas",
        "files": [MODEL, NEW],
        "acceptance": "Rechazar baja sensibilidad",
        "verification": "make test-products",
    }


@pytest.mark.parametrize(
    "body",
    [
        BODY.replace("Detectar fugas", "_No response_"),
        BODY.replace("Rechazar baja sensibilidad", ""),
        BODY.replace("Objetivo", "Archivos editables"),
        BODY + "### Verificación\nmake test-unit",
        BODY.replace("make test-products", "make test-unit && make apply"),
        BODY.replace("make test-products", "make window-up EXECUTE=1"),
        BODY.replace(NEW, MODEL),
        BODY.replace(NEW, f"{NEW}\nml-platform/src/data/a.py\nml-platform/src/models/b.py"),
        BODY.replace(NEW, "ml-platform/src/data/../models/model.py"),
        BODY.replace(NEW, "ml-platform/src/models/*.py"),
        BODY.replace(NEW, ".github/workflows/ci.yml"),
        BODY.replace(NEW, "products/tests/test_pump_leak.py"),
        BODY + "\n$(id)",
    ],
)
def test_rejects_malformed_or_unsafe_issue(body: str) -> None:
    with pytest.raises(ValueError):
        flow.parse_spec(body)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    root = tmp_path.resolve()
    (root / MODEL).parent.mkdir(parents=True)
    (root / MODEL).write_text(ORIGINAL)
    (root / NEW).parent.mkdir(parents=True)
    return root


def test_applies_scoped_edits_in_order_and_creates_new_file(root: Path) -> None:
    edits = [EDIT, CREATE, {"path": MODEL, "old": "0.8", "new": "0.9"}]
    flow.materialize(root, flow.parse_spec(BODY), edits)
    assert (root / MODEL).read_text() == ORIGINAL.replace(EDIT["old"], "min_recall: 0.9")
    assert (root / NEW).read_text() == CREATE["new"]


@pytest.mark.parametrize(
    "invalid",
    [
        {**EDIT, "path": "ml-platform/src/models/other.py"},
        {**EDIT, "path": ".github/CODEOWNERS"},
        {**EDIT, "old": "missing"},
        {**EDIT, "old": "min_"},
        {**EDIT, "old": "", "new": "replacement"},
        {**EDIT, "old": "0.8", "new": "bad\x00text"},
        {**EDIT, "old": "0.8", "new": "x" * 60_001},
        {**EDIT, "command": "make apply"},
    ],
)
def test_bad_final_edit_leaves_all_files_untouched(root: Path, invalid: dict) -> None:
    with pytest.raises(ValueError):
        flow.materialize(root, flow.parse_spec(BODY), [EDIT, CREATE, invalid])
    assert (root / MODEL).read_text() == ORIGINAL
    assert not (root / NEW).exists()


@pytest.mark.parametrize("symlink_parent", [True, False])
def test_rejects_symlink_before_read_or_write(root: Path, symlink_parent: bool) -> None:
    target = root / "protected"
    if symlink_parent:
        target.mkdir()
        (root / NEW).parent.rmdir()
        (root / NEW).parent.symlink_to(target, target_is_directory=True)
    else:
        (root / NEW).symlink_to(target)
    with pytest.raises(ValueError, match="Invalid editable file"):
        flow.materialize(root, flow.parse_spec(BODY), [EDIT, CREATE])
    assert (root / MODEL).read_text() == ORIGINAL
    assert not (target / "sensors.py" if symlink_parent else target).exists()


@pytest.fixture
def review(root: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[dict, Mock]:
    issue = root / "issue.json"
    issue.write_text(
        json.dumps(
            {"number": 7, "body": BODY, "state": "open", "labels": [{"name": "factory:build"}]}
        )
    )
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/project")
    monkeypatch.setenv("FACTORY_ISSUE", str(issue))
    git = Mock(return_value=f"{MODEL}\n")
    monkeypatch.setattr(flow.subprocess, "check_output", git)
    head = {
        "ref": f"factory/7-42-{flow.fingerprint(BODY)}",
        "repo": {"full_name": "owner/project"},
        "sha": "b" * 40,
    }
    return {"pull_request": {"head": head, "base": {"sha": "a" * 40}}}, git


def test_reviewer_rejects_edited_issue_before_reading_diff(root: Path, review: tuple) -> None:
    event, git = review
    edited = BODY.replace("Detectar fugas", "Cambiar los criterios")
    (root / "issue.json").write_text(json.dumps({"number": 7, "body": edited}))
    with pytest.raises(ValueError, match="changed after authorization"):
        flow.review_context(root, event)
    git.assert_not_called()


def test_reviewer_rejects_fork_with_matching_branch(root: Path, review: tuple) -> None:
    event, git = review
    event["pull_request"]["head"]["repo"]["full_name"] = "fork/project"
    with pytest.raises(ValueError, match="internal factory branch"):
        flow.review_context(root, event)
    git.assert_not_called()


@pytest.mark.parametrize("withdrawal", [{"state": "closed"}, {"labels": []}])
def test_reviewer_rejects_withdrawn_authorization(
    root: Path, review: tuple, withdrawal: dict
) -> None:
    event, git = review
    path = root / "issue.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), **withdrawal}))
    with pytest.raises(ValueError, match="authorization"):
        flow.review_context(root, event)
    git.assert_not_called()


def test_reviewer_checks_all_changed_paths_before_loading_diff(root: Path, review: tuple) -> None:
    event, git = review
    git.return_value = f"{MODEL}\n.github/workflows/ci.yml\n"
    with pytest.raises(ValueError, match="approved scope"):
        flow.review_context(root, event)
    git.assert_called_once()
    assert "--name-only" in git.call_args.args[0]


def test_reviewer_uses_the_same_revisions_for_both_diffs(root: Path, review: tuple) -> None:
    event, git = review
    git.side_effect = [f"{MODEL}\n", "+min_recall: 0.8\n"]
    with patch.object(flow, "context", return_value={"spec": flow.parse_spec(BODY)}):
        context = flow.review_context(root, event)
    assert context["diff"] == "+min_recall: 0.8\n"
    assert git.call_count == 2
    for call in git.call_args_list:
        command = call.args[0]
        assert command[-1] == "a" * 40 + "..." + "b" * 40
        assert {"--no-ext-diff", "--no-textconv", "--no-renames"} <= set(command)


@pytest.mark.parametrize(
    ("outcome", "message"),
    [((False, "blocked"), "Review blocked"), (flow.agent.AgentError("stopped"), "stopped")],
)
def test_review_cost_is_reported_even_when_the_review_does_not_pass(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    outcome: object,
    message: str,
) -> None:
    (tmp_path / "event.json").write_text("{}")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(tmp_path / "event.json"))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))
    monkeypatch.setattr(sys, "argv", ["flow", "security"])
    monkeypatch.setattr(flow, "review_context", Mock(return_value={}))
    monkeypatch.setattr(flow.agent, "USAGE", [])

    def review(role: str, context: dict) -> tuple[bool, str]:
        flow.agent.USAGE.append({"model": "m%1", "input_tokens": 10, "output_tokens": 5})
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(flow.agent, "review", review)
    with pytest.raises((SystemExit, flow.agent.AgentError), match=message):
        flow.main()
    assert capsys.readouterr().out == (
        "::notice title=Factory usage::security: model=m%251, input_tokens=10, output_tokens=5\n"
    )


@pytest.mark.parametrize(
    "change", [{"state": "closed"}, {"labels": []}, {"body": "Changed"}, {"number": 2}]
)
def test_publication_rechecks_issue(change: dict) -> None:
    issue = {"number": 1, "state": "open", "body": BODY, "labels": [{"name": "factory:build"}]}
    flow.check_authorization(issue, issue)
    with pytest.raises(ValueError, match="authorization"):
        flow.check_authorization(issue, {**issue, **change})
