"""Pure-function unit tests: command guard, path ownership, quota math, planner, secrets."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from app.command_guard import (
    CommandRejected,
    parse_command,
    run_verify_command,
    scrubbed_env,
)
from app.secrets_store import SecretStore, redact, redact_obj
from app.services.engine import audit_feedback_items, parse_audit_verdict, summarize_test_failures
from app.services.planner import (
    build_rule_plan,
    llm_plan_prompt,
    topo_order,
    validate_dag,
    validate_llm_plan,
)
from app.services.usage_calc import aggregate_usage, amount_in_account_unit, compute_account_quota
from app.services.worktree import (
    artifact_kind,
    deliverables_satisfied,
    find_violations,
    normalize_allowed,
    normalize_rel,
    path_allowed,
    paths_overlap,
    safe_join,
)


# ---------------------------------------------------------------------------
# command guard
# ---------------------------------------------------------------------------
def test_parse_command_allows_safe_verification_commands():
    assert parse_command("python -m py_compile src/app.py") == ["python", "-m", "py_compile", "src/app.py"]
    assert parse_command("python -m pytest -q tests/test_a.py")[:4] == ["python", "-m", "pytest", "-q"]
    assert parse_command("git diff --stat") == ["git", "diff", "--stat"]
    assert parse_command("npm run build") == ["npm", "run", "build"]


@pytest.mark.parametrize("cmd", [
    "rm -rf /",
    "bash -c 'echo hi'",
    "powershell -Command Get-ChildItem",
    "cmd /c dir",
    "curl http://example.com",
    "python -m pytest && rm -rf .",
    "python -c 'print(1)' | cat",
    "python -c 'import os; os.system(\"id\")'",
    "python x.py > out.txt",
    "python x.py $(whoami)",
    "python x.py `id`",
    "git push origin main",
    "git reset --hard",
    "git config user.name x",
    "python -m pip install requests",
    "python -c 'import os' ; whoami",
    "sudo python x.py",
    "sh -c id",
    "python ../../etc/passwd",
    "",
    "   ",
    "node --eval 1",
    "unknown-binary --flag",
])
def test_parse_command_rejects_dangerous_or_unlisted_commands(cmd):
    with pytest.raises(CommandRejected):
        parse_command(cmd)


@pytest.mark.asyncio
async def test_run_verify_command_success_failure_timeout_and_env(tmp_path):
    ok = await run_verify_command("python -m py_compile good.py", cwd=str(tmp_path)) if False else None
    (tmp_path / "good.py").write_text("x = 1\n", encoding="utf-8")
    res = await run_verify_command("python -m py_compile good.py", cwd=str(tmp_path), timeout=20)
    assert res.passed is True and res.exit_code == 0
    assert res.to_dict()["command"] == "python -m py_compile good.py"

    (tmp_path / "bad.py").write_text("def broken(:\n", encoding="utf-8")
    res = await run_verify_command("python -m py_compile bad.py", cwd=str(tmp_path), timeout=20)
    assert res.passed is False and res.exit_code != 0
    assert "SyntaxError" in res.output or "invalid syntax" in res.output.lower()

    (tmp_path / "probe.py").write_text(
        "import os\nprint(os.environ.get('OPENAI_API_KEY', 'MISSING'))\nprint(os.environ.get('QF_NORMAL_FLAG', 'MISSING'))\n",
        encoding="utf-8",
    )
    os.environ["OPENAI_API_KEY"] = "sk-should-not-leak-1234567890"
    os.environ["QF_NORMAL_FLAG"] = "visible"
    try:
        res = await run_verify_command("python probe.py", cwd=str(tmp_path), timeout=20)
    finally:
        os.environ.pop("OPENAI_API_KEY", None)
        os.environ.pop("QF_NORMAL_FLAG", None)
    assert res.passed is True, res.output
    assert res.output.splitlines() == ["MISSING", "MISSING"], res.output
    assert "sk-should-not-leak" not in res.output

    (tmp_path / "sleep.py").write_text("import time\ntime.sleep(10)\n", encoding="utf-8")
    res = await run_verify_command("python sleep.py", cwd=str(tmp_path), timeout=1)
    assert res.passed is False and res.timed_out is True
    assert "timeout" in res.output

    res = await run_verify_command("rm -rf .", cwd=str(tmp_path), timeout=5)
    assert res.passed is False
    assert "[rejected:" in res.output


def test_scrubbed_env_drops_secret_variables():
    os.environ["QF_TEST_SECRET_TOKEN"] = "top-secret"
    os.environ["OPENAI_API_KEY"] = "sk-test-1234567890"
    try:
        env = scrubbed_env({"GF_EXTRA": "1"})
    finally:
        os.environ.pop("QF_TEST_SECRET_TOKEN", None)
        os.environ.pop("OPENAI_API_KEY", None)
    assert "QF_TEST_SECRET_TOKEN" not in env
    assert "OPENAI_API_KEY" not in env
    assert env["GF_EXTRA"] == "1"
    assert "PATH" in env or "Path" in env


# ---------------------------------------------------------------------------
# path ownership
# ---------------------------------------------------------------------------
def test_normalize_rel_rejects_traversal_and_absolute_paths():
    assert normalize_rel("src\\app.py") == "src/app.py"
    assert normalize_rel("./docs/a.md") == "docs/a.md"
    for bad in ("../x", "src/../../x", "/etc/passwd", "C:\\Windows\\a", "", "   ", "."):
        with pytest.raises(ValueError):
            normalize_rel(bad)
    with pytest.raises(ValueError):
        normalize_allowed(["src/", "../evil"])
    assert normalize_allowed(["src/", "./src/", "docs"]) == ["src/", "docs"]


def test_path_allowed_and_violations():
    allowed = ["src/", "docs/architecture.md", "README.md"]
    assert path_allowed("src/a.py", allowed)
    assert path_allowed("src/deep/nested/b.py", allowed)
    assert path_allowed("docs/architecture.md", allowed)
    assert not path_allowed("docs/other.md", allowed)
    assert path_allowed("README.md", allowed)
    assert not path_allowed("tests/test_a.py", allowed)
    assert not path_allowed("src_extra/a.py", allowed)  # prefix must be a directory boundary
    assert find_violations(["src/a.py", "tests/t.py", "docs/architecture.md"], allowed) == ["tests/t.py"]
    assert path_allowed("anything.txt", ["**"])
    assert not path_allowed("src/a.py", [])


def test_paths_overlap_detection():
    assert not paths_overlap(["src/"], ["assets/"])
    assert not paths_overlap(["src/a.py"], ["src/b.py"])
    assert not paths_overlap(["README.md"], ["docs/"])
    assert paths_overlap(["src/"], ["src/app.py"])
    assert paths_overlap(["src/"], ["src/"])
    assert paths_overlap(["docs/"], ["docs/a.md"])
    assert paths_overlap(["**"], ["src/"])
    assert paths_overlap(["src"], ["src/x.py"])


def test_safe_join_and_deliverables(tmp_path):
    joined = safe_join(str(tmp_path), "src/a.py")
    assert Path(joined) == tmp_path / "src" / "a.py"
    with pytest.raises(ValueError):
        safe_join(str(tmp_path), "../outside.txt")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("x=1", encoding="utf-8")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "a.svg").write_text("<svg/>", encoding="utf-8")
    ok, missing = deliverables_satisfied(str(tmp_path), ["src/a.py", "assets/", "src/missing.py"])
    assert ok is False and missing == ["src/missing.py"]
    ok, missing = deliverables_satisfied(str(tmp_path), ["src/a.py", "assets/"])
    assert ok is True and missing == []
    assert artifact_kind("assets/a.svg") == "art"
    assert artifact_kind("docs/a.md") == "doc"
    assert artifact_kind("src/a.py") == "code"
    assert artifact_kind("tests/test_a.py") == "code"


# ---------------------------------------------------------------------------
# usage / quota math
# ---------------------------------------------------------------------------
def test_quota_accounting_unknown_is_not_zero():
    account = {"quota_limit": None, "quota_used_manual": None, "quota_unit": "credits",
               "quota_source": "unknown", "quota_updated_at": None}
    quota = compute_account_quota(account, [])
    assert quota["limit"] is None and quota["remaining"] is None
    assert quota["unknown"] is True and quota["exhausted"] is False
    assert quota["used"] == 0.0

    account2 = {"quota_limit": 100.0, "quota_used_manual": 10.0, "quota_unit": "credits",
                "quota_source": "manual", "quota_updated_at": None}
    records = [
        {"credits": 12.5, "cost_usd": None, "tokens_in": 100, "tokens_out": 50,
         "source": "provider_reported", "is_estimated": False},
        {"credits": 3.0, "cost_usd": None, "tokens_in": 10, "tokens_out": 5,
         "source": "simulated", "is_estimated": True},
    ]
    quota2 = compute_account_quota(account2, records)
    assert quota2["used"] == 25.5
    assert quota2["remaining"] == 74.5
    assert quota2["exhausted"] is False
    assert quota2["source"] == "simulated"
    assert quota2["is_estimated"] is True

    account3 = {"quota_limit": 10.0, "quota_used_manual": 0.0, "quota_unit": "credits",
                "quota_source": "manual", "quota_updated_at": None}
    quota3 = compute_account_quota(account3, [{"credits": 10.0, "source": "manual", "is_estimated": False}])
    assert quota3["remaining"] == 0.0 and quota3["exhausted"] is True

    # USD-denominated API account uses cost_usd, not credits
    account_usd = {"quota_limit": 5.0, "quota_used_manual": None, "quota_unit": "usd",
                   "quota_source": "manual", "quota_updated_at": None}
    assert amount_in_account_unit({"credits": 3.0, "cost_usd": 0.25}, "usd") == 0.25
    quota_usd = compute_account_quota(account_usd, [{"credits": 3.0, "cost_usd": 0.5, "source": "provider_reported"}])
    assert quota_usd["used"] == 0.5 and quota_usd["remaining"] == 4.5

    agg = aggregate_usage(records)
    assert agg["records"] == 2 and agg["tokens_total"] == 165
    assert agg["credits"] == 15.5 and agg["cost_usd"] is None


# ---------------------------------------------------------------------------
# planner / DAG / audit parsing
# ---------------------------------------------------------------------------
class _P:
    code_dir = "src"
    art_dir = "assets"


def test_rule_plan_dag_and_parallel_scopes():
    class _R:
        def __init__(self, key, rid):
            self.template_key = key
            self.id = rid

    roles = [_R(k, i + 1) for i, k in enumerate(
        ["architect", "developer", "art_director", "qa", "reviewer", "release_engineer"])]
    plan = build_rule_plan("实现一个待办事项模块", _P(), roles)
    specs = plan["tasks"]
    assert [s["role_key"] for s in specs] == ["architect", "developer", "art_director", "qa", "release_engineer"]
    deps = {i: [] for i in range(len(specs))}
    key_to_i = {s["key"]: i for i, s in enumerate(specs)}
    for i, s in enumerate(specs):
        deps[i] = [key_to_i[k] for k in s["depends_on_keys"]]
    assert validate_dag(deps) == []
    assert deps[key_to_i["dev"]] == [key_to_i["arch"]]
    assert deps[key_to_i["art"]] == [key_to_i["arch"]]
    # dev and art have disjoint scopes and can run in parallel
    dev, art = specs[key_to_i["dev"]], specs[key_to_i["art"]]
    assert not paths_overlap(dev["allowed_paths"], art["allowed_paths"])
    assert dev["verify_commands"][0].startswith("python -m py_compile src/")
    assert art["deliverables"][0].endswith(".svg")
    # templates actually provide prompts for every role
    prompt = llm_plan_prompt("需求", _P())
    assert "技术总监" in prompt and "developer" in prompt and "JSON" in prompt


def test_dag_validation_and_topo_order():
    assert validate_dag({1: [], 2: [1], 3: [1], 4: [2, 3]}) == []
    errs = validate_dag({1: [2], 2: [1]})
    assert any("环" in e for e in errs)
    assert any("不存在" in e for e in validate_dag({1: [9]}))
    assert any("自身" in e for e in validate_dag({1: [1]}))
    order = topo_order([1, 2, 3, 4], {1: [], 2: [1], 3: [1], 4: [2, 3]})
    assert order.index(1) < order.index(2) < order.index(4)
    assert order.index(1) < order.index(3) < order.index(4)


def test_llm_plan_validation_rejects_bad_output():
    good = """```json
    {"summary": "ok", "tasks": [
      {"title": "设计", "role_key": "architect", "allowed_paths": ["docs/"], "deliverables": ["docs/a.md"], "depends_on": []},
      {"title": "开发", "role_key": "developer", "allowed_paths": ["src/"], "deliverables": ["src/a.py"],
       "verify_commands": ["python -m py_compile src/a.py"], "depends_on": [0], "max_retries": 2}
    ]}```"""
    parsed = validate_llm_plan(good, _P())
    assert parsed["planner"] == "llm" and len(parsed["tasks"]) == 2
    assert parsed["tasks"][1]["depends_on"] == [0]

    with pytest.raises(ValueError):
        validate_llm_plan('{"tasks":[{"title":"x","role_key":"hacker","allowed_paths":["src/"]}]}', _P())
    with pytest.raises(ValueError):
        validate_llm_plan('{"tasks":[{"title":"x","role_key":"developer","allowed_paths":["../"],"deliverables":[]}]}', _P())
    with pytest.raises(ValueError):
        validate_llm_plan('{"tasks":[{"title":"x","role_key":"developer","allowed_paths":["src/"],'
                          '"verify_commands":["rm -rf /"]}]}', _P())
    with pytest.raises(ValueError):
        validate_llm_plan('{"tasks":[{"title":"a","role_key":"developer","allowed_paths":["src/"],"depends_on":[1]},'
                          '{"title":"b","role_key":"developer","allowed_paths":["tests/"],"depends_on":[0]}]}', _P())
    with pytest.raises(ValueError):
        validate_llm_plan("not json at all", _P())


def test_audit_verdict_parsing_and_feedback():
    text = '审计完成：\n```json\n{"verdict":"rework","summary":"有主要问题","issues":[{"severity":"major","file":"src/a.py","message":"缺少校验"},{"severity":"minor","file":"src/a.py","message":"注释"}]}\n```'
    v = parse_audit_verdict(text)
    assert v["verdict"] == "rework" and len(v["issues"]) == 2
    items = audit_feedback_items(v)
    assert len(items) == 1 and "缺少校验" in items[0]
    assert parse_audit_verdict('{"verdict":"pass","summary":"ok","issues":[]}')["verdict"] == "pass"
    assert parse_audit_verdict('{"verdict":"maybe"}') is None
    assert parse_audit_verdict("no json") is None
    summary = summarize_test_failures({"commands": [{"command": "python -m py_compile a.py", "passed": False,
                                                     "exit_code": 1, "output": "SyntaxError: bad"}],
                                       "deliverables": {"missing": []}})
    assert "py_compile" in summary and "SyntaxError" in summary


# ---------------------------------------------------------------------------
# secrets
# ---------------------------------------------------------------------------
def test_secret_store_vault_and_redaction(tmp_path):
    store = SecretStore(backend="vault")
    secret = "sk-unit-test-SECRET-abc123456789"
    ref = store.set_secret(secret)
    assert ref.startswith("vault:qf-")
    assert secret not in ref
    assert store.get_secret(ref) == secret
    # encrypted at rest: neither vault file contains plaintext
    data_dir = store.settings.data_dir
    assert secret.encode() not in (data_dir / "vault.enc").read_bytes()
    assert secret.encode() not in (data_dir / "vault.key").read_bytes()
    # redaction masks the registered value and generic token shapes
    assert secret not in redact(f"error with {secret} inside")
    assert "***REDACTED***" in redact(f"error with {secret} inside")
    assert "sk-" not in redact("key sk-abcdefghijklmnopqrstuvwxyz")
    masked = redact_obj({"msg": f"Bearer {secret}", "nested": [secret, 1]})
    assert secret not in str(masked)
    store.delete_secret(ref)
    assert store.get_secret(ref) is None
