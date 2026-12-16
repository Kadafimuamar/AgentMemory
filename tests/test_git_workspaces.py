import json

import pytest
from test_git_discovery import commit, project as project
from typer.testing import CliRunner

from agentmemory.cli import app
from agentmemory.git_intelligence.service import report, scan
from agentmemory.git_intelligence.summary import summary
from agentmemory.git_intelligence.workspaces.graph import inventory


def put(root, path, text):
    p = root / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf8")


def test_mixed_workspace_and_cycles(project, monkeypatch):
    root = project.directory
    put(root, "package.json", '{"name":"web","workspaces":{"packages":["apps/*"]}}')
    put(root, "apps/client/package.json", '{"name":"client","devDependencies":{"@ui/lib":"workspace:*"}}')
    put(root, "apps/lib/package.json", '{"name":"@ui/lib","peerDependencies":{"client":"*"}}')
    put(root, "pyproject.toml", """[project]
name="server"
dependencies=["API_lib>=1"]
[tool.uv.workspace]
members=["libs/**"]
exclude=["libs/ignore"]
[tool.uv.sources]
api-lib={workspace=true}
""")
    put(root, "libs/api/pyproject.toml", '[project]\nname="api.lib"')
    put(root, "libs/ignore/pyproject.toml", '[project]\nname="api-lib"')
    for folder in ("libs/api", "libs/ignore"):
        put(root, folder+"/common.py", "pass")
        put(root, folder+"/test_common.py", "import common")
    commit(root, "Mixed")
    scan(project)
    result = inventory(report(project))
    assert len(result["packages"]) == 6
    assert len(result["dependencies"]) == 3
    assert inventory(report(project), ".")["dependencies"][0]["target"] == "libs/api"
    rows = report(project, package="libs/api", kind="import")["items"]
    assert len(rows) == 1 and rows[0]["other"] == "libs/api/common.py"
    assert summary(project, budget=4096)["workspace_count"] == 2
    monkeypatch.chdir(root)
    for args in (["packages"], ["dependencies","--package","apps/client"], ["findings","--package","apps/client"]):
        response = CliRunner().invoke(app, ["git", *args, "--json","--db",str(project.database)])
        assert response.exit_code == 0, response.output
        assert "apps/client" in response.stdout
    assert "apps/lib" in json.dumps(inventory(report(project), "apps/client")["dependents"])


def test_pnpm_quick_scan_and_unsafe_yaml(project):
    root = project.directory
    put(root, "pnpm-workspace.yaml", 'packages: ["apps/[ab]?", "!apps/ac"]')
    put(root, "package.json", '{"name":"root","optionalDependencies":{"lib":"workspace:*"}}')
    for name in ("ab","ac"):
        put(root, f"apps/{name}/package.json", '{"name":"lib"}')
    commit(root, "pnpm")
    scan(project, quick=True)
    assert inventory(report(project))["dependencies"][0]["target"] == "apps/ab"
    put(root, "pnpm-workspace.yaml", 'packages: ["apps/*"]')
    commit(root, "Ambiguous")
    scan(project)
    data = inventory(report(project))
    assert not data["dependencies"] and data["unresolved"]
    put(root, "pnpm-workspace.yaml", "packages: &a [*a]")
    commit(root, "Unsafe")
    assert scan(project)["state"] == "partial"
    assert not inventory(report(project))["dependencies"]


@pytest.mark.parametrize("count", [0, 1, 9, 10, 100])
def test_summary_baseline_is_exact_full_report(count, monkeypatch):
    import copy

    from agentmemory._mcp.context_budget import BudgetMeasurement, measurement

    rows = [
        {
            "kind": "import",
            "path": f"café_{index}.py",
            "other": "日本語 — ç",
            "sha256": "x" * 64,
            "head_sha256": "y" * 64,
            "id": index,
            "previous": f"old_{index}.py" if index % 3 == 0 else f"café_{index}.py",
            "rule": "r",
            "parents": [],
            "old": 1,
            "new": 2,
        }
        for index in range(count)
    ]
    monkeypatch.setattr(
        "agentmemory.git_intelligence.summary.report",
        lambda *args, **kwargs: {
            "head": "abc",
            "state": "ready",
            "message": "m",
            "commits": 1,
            "gaps": [],
            "config": {},
            "items": copy.deepcopy(rows),
        },
    )
    sample = BudgetMeasurement()
    token = measurement.set(sample)
    try:
        result = summary(object(), budget=10_000_000, kind="import")
    finally:
        measurement.reset(token)

    # Nothing is omitted at this budget, so the baseline must equal the
    # exact serialized report that is sent: stripped records, array
    # indentation and separators, and omitted=0 across digit boundaries.
    assert result["omitted"] == 0 and len(result["items"]) == count
    assert all("sha256" not in item for item in result["items"])
    sent = len(json.dumps(result, ensure_ascii=False, indent=2).encode("utf-8"))
    assert sample.before_bytes == sent
