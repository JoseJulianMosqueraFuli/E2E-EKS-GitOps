import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2]), *sys.path]):
    from scripts.factory import metrics

REPO = "example/factory"
BRANCH = "factory/7-42-" + "a" * 20
BOT = "example[bot]"


@pytest.fixture
def routes(monkeypatch: pytest.MonkeyPatch) -> dict:
    head = {"ref": BRANCH, "repo": {"full_name": REPO}}
    pull = {
        "number": 8,
        "merged_at": "2026-11-18T13:30:00Z",
        "head": head,
        "user": {"type": "Bot", "login": BOT},
    }
    roles = ["propose", "Factory / correctness", "Factory / security", "Factory / tests"]
    jobs = [
        {"name": name, "check_run_url": f"https://api.github.com/repos/{REPO}/check-runs/{i}"}
        for i, name in enumerate(roles, 1)
    ]
    data = {
        "pulls?state=all&sort=created&direction=desc&per_page=20": [
            pull,
            dict(pull, user={"type": "User"}),
            dict(pull, head=dict(head, ref="fix/normal")),
            dict(pull, head=dict(head, repo={"full_name": "fork/factory"})),
        ],
        "issues/7": {"created_at": "2026-11-18T11:00:00Z"},
        "pulls/8": {"commits": 1},
        "pulls/8/reviews?per_page=100": [{"user": {"type": "User"}, "state": "APPROVED"}],
        "actions/workflows/factory-build.yml/runs?event=issues&per_page=100": {
            "workflow_runs": [
                {"conclusion": flag} for flag in ("failure", "skipped", "success", None)
            ]
        },
        "actions/workflows/factory-review.yml/runs?event=pull_request&branch=factory%2F"
        + BRANCH.split("/")[1]
        + "&per_page=100": {
            "total_count": 1,
            "workflow_runs": [{"head_branch": BRANCH, "head_repository": head["repo"], "id": 43}],
        },
        "actions/runs/42/jobs?filter=all&per_page=100": {"total_count": 1, "jobs": jobs[:1]},
        "actions/runs/43/jobs?filter=all&per_page=100": {"total_count": 3, "jobs": jobs[1:]},
    }
    for i, name in enumerate(roles, 1):
        data[f"check-runs/{i}/annotations?per_page=100"] = [
            {
                "title": "Factory usage",
                "message": f"{name.split()[-1]}: model=test, input_tokens=2, "
                "output_tokens=1, cache_read_input_tokens=3",
            }
        ]

    def get(path: str, token: str | None) -> tuple[int, object]:
        assert path.startswith(f"/repos/{REPO}/")
        return 200, data[path.removeprefix(f"/repos/{REPO}/")]

    monkeypatch.setattr(metrics.preflight, "_get", get)
    return data


def test_factory_metrics_measure_the_same_accepted_pr(
    routes: dict, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    monkeypatch.setenv("FACTORY_BOT", BOT)
    monkeypatch.setattr(sys, "argv", ["metrics", "--repo", REPO])
    metrics.main()
    report = json.loads(capsys.readouterr().out)
    assert report["pr_muestra"] == 4
    assert report["porcentaje_fabrica"] == 25
    assert report["porcentaje_aprobado_sin_retrabajo"] == 100
    assert report["mediana_horas_issue_a_merge"] == 2.5
    assert report["media_tokens_por_pr_integrado"] == 24
    assert report["construcciones_finalizadas"] == 2
    assert report["porcentaje_construcciones_fallidas"] == 50
    routes["pulls/8"]["commits"] = 2
    assert metrics.Metrics(REPO, None).report()["porcentaje_aprobado_sin_retrabajo"] == 0


def test_empty_sample_does_not_invent_performance(routes: dict) -> None:
    report = metrics.Metrics(REPO, None).report("different[bot]")
    assert report["pr_fabrica"] == 0
    assert report["porcentaje_aprobado_sin_retrabajo"] is None
    assert report["media_tokens_por_pr_integrado"] is None
    assert report["mediana_horas_issue_a_merge"] is None


@pytest.mark.parametrize("missing", ["jobs", "annotation", "duplicate", "malformed", "partial"])
def test_incomplete_reports_do_not_bill_missing_data_as_zero(routes: dict, missing: str) -> None:
    rows = routes["check-runs/2/annotations?per_page=100"]
    if missing == "jobs":
        routes["actions/runs/43/jobs?filter=all&per_page=100"]["total_count"] = 150
    if missing == "annotation":
        rows.clear()
    if missing == "duplicate":
        rows.append(rows[0])
    if missing == "malformed":
        rows[0]["message"] += ", output_tokens=-1"
    if missing == "partial":
        rows[0]["message"] = "correctness: model=test, input_tokens=1"
    report = metrics.Metrics(REPO, None).report()
    assert report["pr_con_evidencia_incompleta"] == [8]
    assert report["media_tokens_por_pr_integrado"] is None
    assert report["mediana_horas_issue_a_merge"] == 2.5
