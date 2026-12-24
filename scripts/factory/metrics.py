import argparse
import json
import os
import re
from datetime import datetime
from statistics import median
from urllib.parse import quote

from scripts.factory import agent, preflight

BRANCH = re.compile(r"factory/([1-9]\d*)-([1-9]\d*)-[0-9a-f]{20}")
USAGE = re.compile(r"(propose|correctness|security|tests): model=[a-z0-9.-]+, (.+)")


def _percent(count: int, total: int) -> float | None:
    return round(100 * count / total, 2) if total else None


def _tokens(message: str, role: str) -> int | None:
    match = USAGE.fullmatch(message)
    if not match or match[1] != role:
        return None
    counts = {}
    for item in match[2].split(", "):
        key, _, value = item.partition("=")
        if key in counts or key not in agent.TOKEN_FIELDS or not re.fullmatch("[0-9]{1,12}", value):
            return None
        counts[key] = int(value)
    if not {"input_tokens", "output_tokens"} <= counts.keys():
        return None
    return sum(counts.values())


class Metrics:
    def __init__(self, repo: str, token: str | None):
        self.repo = preflight.repository(repo)
        self.token = token
        self.remaining = 60

    def get(self, route: str) -> object:
        if self.remaining == 0:
            raise ValueError("Request limit reached")
        self.remaining -= 1
        status, data = preflight._get(f"/repos/{self.repo}/{route}", self.token)
        if status != 200:
            raise ValueError(f"GitHub HTTP {status}")
        return data

    def record(self, route: str) -> dict:
        data = self.get(route)
        if not isinstance(data, dict):
            raise ValueError("Missing GitHub record")
        return data

    def rows(self, route: str, key: str | None = None) -> list[dict]:
        data = self.get(route)
        if key:
            if not isinstance(data, dict) or not isinstance(data.get(key), list):
                raise ValueError("Missing list")
            if data.get("total_count") != len(data[key]):
                raise ValueError("Incomplete page")
            data = data[key]
        if not isinstance(data, list) or not all(isinstance(entry, dict) for entry in data):
            raise ValueError("Invalid list")
        if len(data) >= 100:
            raise ValueError("Truncated list")
        return data

    def usage(self, branch: str, build: int) -> int:
        reviews = self.rows(
            "actions/workflows/factory-review.yml/runs?event=pull_request"
            f"&branch={quote(branch, safe='')}&per_page=100",
            "workflow_runs",
        )
        runs = [build]
        for run in reviews:
            if (
                run["head_branch"] != branch
                or run["head_repository"]["full_name"] != self.repo
                or type(run["id"]) is not int
            ):
                raise ValueError("Unexpected review source")
            runs.append(run["id"])
        total = 0
        seen = set()
        for run_id in runs:
            jobs = self.rows(f"actions/runs/{run_id}/jobs?filter=all&per_page=100", "jobs")
            for job in jobs:
                role = job["name"].removeprefix("Factory / ")
                if role not in (("propose",) if run_id == build else agent.REVIEWERS):
                    continue
                if job.get("conclusion") == "skipped":
                    continue
                check = re.search(r"/check-runs/([1-9]\d*)$", job["check_run_url"])
                if not check:
                    raise ValueError("Unknown check run")
                annotations = self.rows(f"check-runs/{check[1]}/annotations?per_page=100")
                values = [
                    _tokens(a["message"], role)
                    for a in annotations
                    if a.get("title") == "Factory usage"
                ]
                if len(values) != 1 or values[0] is None:
                    raise ValueError("Missing or ambiguous usage")
                seen.add(role)
                total += values[0]
        if seen != {"propose", *agent.REVIEWERS}:
            raise ValueError("Incomplete billing evidence")
        return total

    def report(self, bot: str | None = None) -> dict:
        pulls = self.rows("pulls?state=all&sort=created&direction=desc&per_page=20")
        factory, accepted = 0, 0
        durations, first_pass, tokens = [], [], []
        incomplete = []
        for pull in pulls:
            head = pull["head"]
            match = BRANCH.fullmatch(head["ref"])
            if not match or pull["user"]["type"] != "Bot":
                continue
            if bot and pull["user"]["login"] != bot:
                continue
            if (head.get("repo") or {}).get("full_name") != self.repo:
                continue
            factory += 1
            if not pull["merged_at"]:
                continue
            accepted += 1
            number = int(pull["number"])
            try:
                issue = self.record(f"issues/{int(match[1])}")
                start = datetime.fromisoformat(issue["created_at"])
                duration = (datetime.fromisoformat(pull["merged_at"]) - start).total_seconds()
                if duration < 0:
                    raise ValueError("Invalid dates")
                durations.append(duration / 3600)
                detail = self.record(f"pulls/{number}")
                reviews = self.rows(f"pulls/{number}/reviews?per_page=100")
                states = {r["state"] for r in reviews if r["user"]["type"] == "User"}
                first_pass.append(
                    detail["commits"] == 1
                    and "APPROVED" in states
                    and not {"CHANGES_REQUESTED", "DISMISSED"} & states
                )
                tokens.append(self.usage(head["ref"], int(match[2])))
            except (ValueError, KeyError, TypeError, AttributeError):
                incomplete.append(number)
        return {
            "pr_muestra": len(pulls),
            "pr_fabrica": factory,
            "porcentaje_fabrica": _percent(factory, len(pulls)),
            "integrados_fabrica": accepted,
            "porcentaje_aprobado_sin_retrabajo": (
                _percent(sum(first_pass), accepted) if len(first_pass) == accepted else None
            ),
            "mediana_horas_issue_a_merge": (
                round(median(durations), 2) if accepted and len(durations) == accepted else None
            ),
            "media_tokens_por_pr_integrado": (
                round(sum(tokens) / accepted, 2) if accepted and len(tokens) == accepted else None
            ),
            "pr_con_evidencia_incompleta": incomplete,
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure the latest GitHub factory activity")
    parser.add_argument("--repo", required=True)
    args = parser.parse_args()
    metrics = Metrics(args.repo, os.getenv("GH_TOKEN"))
    try:
        builds = metrics.record(
            "actions/workflows/factory-build.yml/runs?event=issues&per_page=100"
        )
        results = [
            r["conclusion"]
            for r in builds["workflow_runs"]
            if r["conclusion"] in ("success", "failure", "timed_out")
        ]
        report = metrics.report(os.getenv("FACTORY_BOT"))
    except (ValueError, KeyError, TypeError):
        raise SystemExit("No se pudo medir la muestra de GitHub. Comprueba el acceso.") from None
    report["construcciones_finalizadas"] = len(results)
    report["porcentaje_construcciones_fallidas"] = _percent(
        len(results) - results.count("success"), len(results)
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["pr_con_evidencia_incompleta"]:
        raise SystemExit("Faltan datos de GitHub para uno o más PR.")


if __name__ == "__main__":
    main()
