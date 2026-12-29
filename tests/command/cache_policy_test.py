import json
import os
import pathlib
import subprocess

import pytest

import pyfltr.command.cache_policy
import pyfltr.command.core_
import pyfltr.command.dispatcher
import pyfltr.config.config
import pyfltr.state.cache
from tests import conftest as _testconf


def test_is_cacheable_true_for_textlint() -> None:
    config = pyfltr.config.config.create_default_config()
    assert pyfltr.command.cache_policy.is_cacheable("textlint", config, additional_args=[])


def test_is_cacheable_false_for_mypy() -> None:
    config = pyfltr.config.config.create_default_config()
    assert not pyfltr.command.cache_policy.is_cacheable("mypy", config, additional_args=[])


def test_is_cacheable_false_with_config_arg() -> None:
    config = pyfltr.config.config.create_default_config()
    assert not pyfltr.command.cache_policy.is_cacheable("textlint", config, additional_args=["--config", "/tmp/t.json"])
    assert not pyfltr.command.cache_policy.is_cacheable("textlint", config, additional_args=["--config=/tmp/t.json"])


def test_is_cacheable_false_with_ignore_path_arg() -> None:
    config = pyfltr.config.config.create_default_config()
    assert not pyfltr.command.cache_policy.is_cacheable("textlint", config, additional_args=["--ignore-path", "/tmp/i"])
    assert not pyfltr.command.cache_policy.is_cacheable("textlint", config, additional_args=["--ignore-path=/tmp/i"])


def test_resolve_config_files_textlint() -> None:
    config = pyfltr.config.config.create_default_config()
    files = pyfltr.command.cache_policy.resolve_config_files("textlint", config, base=pathlib.Path("/tmp"))
    assert pathlib.Path("/tmp/.textlintrc") in files
    assert pathlib.Path("/tmp/.textlintignore") in files
    assert pathlib.Path("/tmp/package.json") in files


def test_resolve_config_files_separates_injected_and_implicit_bases(tmp_path: pathlib.Path) -> None:
    start_cwd = tmp_path / "start"
    effective_cwd = tmp_path / "effective"
    start_cwd.mkdir()
    effective_cwd.mkdir()
    injected = start_cwd / ".textlintrc"
    injected.write_text('{"rules": {}}\n', encoding="utf-8")
    config = pyfltr.config.config.create_default_config()

    files = pyfltr.command.cache_policy.resolve_config_files(
        "textlint",
        config,
        base=effective_cwd,
        injected_config_path=injected,
    )

    assert files[0] == injected
    assert effective_cwd / ".textlintignore" in files
    assert effective_cwd / "package.json" in files
    assert effective_cwd / ".textlintrc" not in files


def _write_pkg(
    node_modules: pathlib.Path,
    name: str,
    package_json: dict,
    files: dict[str, str] | None = None,
) -> pathlib.Path:
    pkg_dir = node_modules.joinpath(*name.split("/"))
    pkg_dir.mkdir(parents=True, exist_ok=True)
    payload = {"name": name, **package_json}
    (pkg_dir / "package.json").write_text(json.dumps(payload), encoding="utf-8")
    for rel, content in (files or {}).items():
        target = pkg_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return pkg_dir


def _setup_textlint_project(tmp_path: pathlib.Path, rules: dict[str, bool]) -> tuple[pathlib.Path, pathlib.Path]:
    node_modules = tmp_path / "node_modules"
    bin_dir = node_modules / ".bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    textlint_bin = bin_dir / ("textlint.cmd" if os.name == "nt" else "textlint")
    textlint_bin.write_text("", encoding="utf-8")

    _write_pkg(
        node_modules,
        "textlint",
        {"version": "14.0.0", "main": "index.js"},
        {"index.js": "module.exports = {};\n"},
    )
    _write_pkg(
        node_modules,
        "rc-config-loader",
        {"version": "4.0.0", "main": "index.js"},
        {
            "index.js": (
                "const fs = require('node:fs');\n"
                "exports.rcFile = (_name, opts) => ({\n"
                "  filePath: opts.configFileName,\n"
                "  config: JSON.parse(fs.readFileSync(opts.configFileName, 'utf8')),\n"
                "});\n"
            ),
        },
    )
    _write_pkg(
        node_modules,
        "@textlint/config-loader",
        {"version": "14.0.0", "main": "index.js"},
        {
            "index.js": "module.exports = {};\n",
            "config-util.js": "exports.isPresetRuleKey = name => name.startsWith('preset-');\n",
            "textlint-module-resolver.js": (
                "const path = require('node:path');\n"
                "exports.TextLintModuleResolver = class {\n"
                "  constructor(opts) { this.base = opts.rulesBaseDirectory || path.resolve(__dirname, '../..'); }\n"
                "  _resolve(prefix, name) {\n"
                "    const pkg = `${prefix}${name}`;\n"
                "    return { moduleName: pkg, filePath: path.join(this.base, pkg, 'index.js') };\n"
                "  }\n"
                "  resolveRulePackageName(name) { return this._resolve('textlint-rule-', name); }\n"
                "  resolvePresetPackageName(name) { return this._resolve('textlint-rule-', name); }\n"
                "  resolveFilterRulePackageName(name) { return this._resolve('textlint-filter-rule-', name); }\n"
                "  resolvePluginPackageName(name) { return this._resolve('textlint-plugin-', name); }\n"
                "};\n"
            ),
        },
    )
    rc_path = tmp_path / ".textlintrc.json"
    rc_path.write_text(json.dumps({"rules": rules}), encoding="utf-8")
    return node_modules, rc_path


def _make_textlint_request(tmp_path: pathlib.Path, rc_path: pathlib.Path) -> pyfltr.command.core_.ExecutionRequest:
    config = pyfltr.config.config.create_default_config()
    config.values["textlint"] = True
    bin_name = "textlint.cmd" if os.name == "nt" else "textlint"
    textlint_bin = tmp_path.resolve() / "node_modules" / ".bin" / bin_name
    target = tmp_path / "doc.md"
    if not target.exists():
        target.write_text("# title\n", encoding="utf-8")
    params = pyfltr.command.core_.ExecutionParams(
        command_info=config.commands["textlint"],
        targets=[target],
        commandline_prefix=[str(textlint_bin)],
        commandline=[str(textlint_bin), "--format", "json", str(target)],
        cache_commandline=[str(textlint_bin), "--format", "json", str(target)],
        additional_args=[],
        fix_mode=False,
        fix_args=None,
        injected_config_path=rc_path,
    )
    return pyfltr.command.core_.ExecutionRequest(
        command="textlint",
        params=params,
        ctx=_testconf.make_execution_context(config, [target], start_cwd=tmp_path),
        env=dict(os.environ),
        start_time=0.0,
        cwd=tmp_path,
    )


def test_textlint_rule_versions_handles_types_only_and_subpath_exports(tmp_path: pathlib.Path) -> None:
    node_modules, rc_path = _setup_textlint_project(tmp_path, {"sample": True})
    _write_pkg(
        node_modules,
        "textlint-rule-sample",
        {
            "version": "1.0.0",
            "main": "index.js",
            "dependencies": {
                "@types/unist": "^2.0.11",
                "math-intrinsics": "^1.0.0",
            },
            "optionalDependencies": {"optional-absent": "^1.0.0"},
        },
        {"index.js": "module.exports = {};\n"},
    )
    _write_pkg(
        node_modules,
        "@types/unist",
        {"version": "2.0.11", "main": "", "types": "index.d.ts"},
        {"index.d.ts": "export interface Node { type: string }\n"},
    )
    _write_pkg(
        node_modules,
        "math-intrinsics",
        {
            "version": "1.0.0",
            "exports": {"./abs": "./abs.js"},
            "dependencies": {"sub-dep": "^1.0.0"},
        },
        {"abs.js": "module.exports = Math.abs;\n"},
    )
    _write_pkg(
        node_modules,
        "sub-dep",
        {"version": "1.0.0", "main": "index.js"},
        {"index.js": "module.exports = 1;\n"},
    )

    request = _make_textlint_request(tmp_path, rc_path)
    versions_v1 = pyfltr.command.cache_policy.textlint_rule_versions(request)
    assert versions_v1 is not None
    joined = "\n".join(f"{k}={v}" for k, v in versions_v1)
    assert "@types/unist" in joined
    assert "math-intrinsics" in joined
    assert "sub-dep" in joined

    _write_pkg(
        node_modules,
        "sub-dep",
        {"version": "1.1.0", "main": "index.js"},
        {"index.js": "module.exports = 2;\n"},
    )
    versions_v2 = pyfltr.command.cache_policy.textlint_rule_versions(request)
    assert versions_v2 is not None
    assert versions_v2 != versions_v1


def test_textlint_rule_versions_tracks_multiple_versions_of_same_subpath_dep(tmp_path: pathlib.Path) -> None:
    node_modules, rc_path = _setup_textlint_project(tmp_path, {"alpha": True, "beta": True})
    alpha_dir = _write_pkg(
        node_modules,
        "textlint-rule-alpha",
        {"version": "1.0.0", "main": "index.js", "dependencies": {"math-intrinsics": "1.0.0"}},
        {"index.js": "module.exports = {};\n"},
    )
    beta_dir = _write_pkg(
        node_modules,
        "textlint-rule-beta",
        {"version": "1.0.0", "main": "index.js", "dependencies": {"math-intrinsics": "2.0.0"}},
        {"index.js": "module.exports = {};\n"},
    )
    _write_pkg(
        alpha_dir / "node_modules",
        "math-intrinsics",
        {"version": "1.0.0", "exports": {"./abs": "./abs.js"}},
        {"abs.js": "module.exports = Math.abs;\n"},
    )
    _write_pkg(
        beta_dir / "node_modules",
        "math-intrinsics",
        {"version": "2.0.0", "exports": {"./abs": "./abs.js"}},
        {"abs.js": "module.exports = Math.abs;\n"},
    )

    request = _make_textlint_request(tmp_path, rc_path)
    versions = pyfltr.command.cache_policy.textlint_rule_versions(request)
    assert versions is not None
    math_entries = [v for k, v in versions if k.endswith(":math-intrinsics")]
    assert any(v.startswith("1.0.0:") for v in math_entries)
    assert any(v.startswith("2.0.0:") for v in math_entries)


@pytest.mark.parametrize(
    ("dep_spec", "dep_files"),
    [
        (None, None),
        ({"version": "1.0.0", "main": "missing.js"}, {}),
        ({"version": "1.0.0", "exports": {".": {"browser": "./browser.js"}}}, {"browser.js": "export {};\n"}),
    ],
)
def test_textlint_rule_versions_returns_none_for_missing_or_broken_required_dep(
    tmp_path: pathlib.Path, dep_spec: dict | None, dep_files: dict[str, str] | None
) -> None:
    node_modules, rc_path = _setup_textlint_project(tmp_path, {"broken": True})
    _write_pkg(
        node_modules,
        "textlint-rule-broken",
        {"version": "1.0.0", "main": "index.js", "dependencies": {"broken-dep": "^1.0.0"}},
        {"index.js": "module.exports = {};\n"},
    )
    if dep_spec is not None:
        _write_pkg(node_modules, "broken-dep", dep_spec, dep_files)

    request = _make_textlint_request(tmp_path, rc_path)
    assert pyfltr.command.cache_policy.textlint_rule_versions(request) is None


def test_textlint_fix_and_lint_reuse_cache_with_types_only_and_subpath_deps(mocker, tmp_path: pathlib.Path) -> None:
    node_modules, rc_path = _setup_textlint_project(tmp_path, {"sample": True})
    _write_pkg(
        node_modules,
        "textlint-rule-sample",
        {
            "version": "1.0.0",
            "main": "index.js",
            "dependencies": {"@types/unist": "^2.0.11", "math-intrinsics": "^1.0.0"},
        },
        {"index.js": "module.exports = {};\n"},
    )
    _write_pkg(
        node_modules,
        "@types/unist",
        {"version": "2.0.11", "main": "", "types": "index.d.ts"},
        {"index.d.ts": "export interface Node { type: string }\n"},
    )
    _write_pkg(
        node_modules,
        "math-intrinsics",
        {"version": "1.0.0", "exports": {"./abs": "./abs.js"}, "dependencies": {"sub-dep": "^1.0.0"}},
        {"abs.js": "module.exports = Math.abs;\n"},
    )
    _write_pkg(
        node_modules,
        "sub-dep",
        {"version": "1.0.0", "main": "index.js"},
        {"index.js": "module.exports = 1;\n"},
    )

    doc = tmp_path / "doc.md"
    doc.write_text("# ok\n", encoding="utf-8")
    bin_name = "textlint.cmd" if os.name == "nt" else "textlint"
    textlint_bin = tmp_path.resolve() / "node_modules" / ".bin" / bin_name
    config = pyfltr.config.config.create_default_config()
    config.values["textlint"] = True
    config.values["textlint-path"] = str(textlint_bin)
    store = pyfltr.state.cache.CacheStore(tmp_path / "cache")

    def fake_run(cmdline, *_args, **_kwargs):
        payload = [
            {
                "filePath": str(doc),
                "messages": [],
                "applyingMessages": [],
                "remainingMessages": [],
            }
        ]
        return subprocess.CompletedProcess(cmdline, returncode=0, stdout=json.dumps(payload))

    runner = mocker.patch("pyfltr.command.process.run_subprocess", side_effect=fake_run)

    def run_once(*, fix_stage: bool) -> pyfltr.command.core_.CommandResult:
        return pyfltr.command.dispatcher.execute_command(
            "textlint",
            _testconf.make_args(),
            _testconf.make_execution_context(
                config, [doc], cache_store=store, cache_run_id="run", fix_stage=fix_stage, start_cwd=tmp_path
            ),
        )

    assert rc_path.is_file()
    assert run_once(fix_stage=True).status == "succeeded"
    assert run_once(fix_stage=False).status == "succeeded"
    assert runner.call_count == 2

    runner.reset_mock()
    fix_cached = run_once(fix_stage=True)
    lint_cached = run_once(fix_stage=False)
    assert runner.call_count == 0
    assert fix_cached.status == "succeeded"
    assert lint_cached.status == "succeeded"
    assert lint_cached.cached is True

    _write_pkg(
        node_modules,
        "sub-dep",
        {"version": "1.1.0", "main": "index.js"},
        {"index.js": "module.exports = 2;\n"},
    )
    runner.reset_mock()
    run_once(fix_stage=True)
    lint_after_dep_change = run_once(fix_stage=False)
    assert runner.call_count == 2
    assert lint_after_dep_change.cached is False

    options = {"max": 5, "style": "plain", "allow": [".", "/", "..", "/ABC/i", "a/b", "https://example.com", r"\d+"]}
    rc_path.write_text(json.dumps({"rules": {"sample": options}}), encoding="utf-8")
    run_once(fix_stage=True)
    assert not run_once(fix_stage=False).cached
    runner.reset_mock()
    run_once(fix_stage=True)
    assert run_once(fix_stage=False).cached
    runner.assert_not_called()

    rules = tmp_path / "prh.yml"
    paths = [rules.name, str(rules)]
    if os.name != "nt":
        link = tmp_path / "linked.yml"
        link.symlink_to(rules)
        paths.append(link.name)
    for path in paths:
        rc_path.write_text(json.dumps({"rules": {"sample": {"rulePaths": [path]}}}), encoding="utf-8")
        for content in ("version: 1\n", "version: 2\n"):
            rules.write_text(content, encoding="utf-8")
            runner.reset_mock()
            run_once(fix_stage=True)
            assert not run_once(fix_stage=False).cached
            assert runner.call_count == 2
