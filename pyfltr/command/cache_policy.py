from __future__ import annotations

import json
import pathlib
import re
import typing

import yaml

import pyfltr.command.core_
import pyfltr.command.invocation
import pyfltr.config.model

_EXTERNAL_REF_ARGS: frozenset[str] = frozenset({"--config", "--ignore-path"})


class CacheStore(typing.Protocol):
    def compute_key(
        self,
        *,
        command: str,
        commandline: list[str],
        fix_stage: bool,
        rule_versions: tuple[tuple[str, str], ...] = (),
        structured_output: bool,
        target_files: list[pathlib.Path],
        config_files: list[pathlib.Path],
        target_base_cwd: pathlib.Path | None = None,
        subproject_cwd: pathlib.Path | None = None,
    ) -> str: ...

    def get(self, command: str, key: str) -> pyfltr.command.core_.CommandResult | None: ...

    def put(self, command: str, key: str, result: pyfltr.command.core_.CommandResult, *, run_id: str | None) -> None: ...


def is_cacheable(
    command: str,
    config: pyfltr.config.model.Config,
    additional_args: list[str],
) -> bool:
    info = config.commands.get(command)
    if info is None or not info.cacheable:
        return False
    for arg in additional_args:
        if arg in _EXTERNAL_REF_ARGS:
            return False
        for ref in _EXTERNAL_REF_ARGS:
            if arg.startswith(f"{ref}="):
                return False
    return True


def resolve_config_files(
    command: str,
    config: pyfltr.config.model.Config,
    base: pathlib.Path | None = None,
    *,
    injected_config_path: pathlib.Path | None = None,
) -> list[pathlib.Path]:
    info = config.commands.get(command)
    if info is None or not info.config_files:
        return []
    root = base if base is not None else pathlib.Path.cwd()
    if injected_config_path is None:
        return [root / name for name in info.config_files]
    injected_names = set(info.config_inject_candidates)
    implicit_files = [root / name for name in info.config_files if name not in injected_names]
    return [injected_config_path, *implicit_files]


_NODE_PACKAGE_NAME = re.compile(r"(?:@[a-z0-9_.-]+/)?[a-z0-9_][a-z0-9_.-]*")


def _textlint_package_name(name: str, prefix: str) -> str:
    scope, slash, local = name.rpartition("/")
    package = local if local.startswith(prefix) else prefix + local
    return scope + slash + package


def _project_package(base: pathlib.Path, name: str) -> tuple[pathlib.Path, str, dict[str, bool]] | None:
    for directory in (base, *base.parents):
        if directory.name == "node_modules":
            continue
        package_dir = directory / "node_modules" / name
        try:
            package_dir.stat()
        except FileNotFoundError:
            continue
        manifest = json.loads((package_dir / "package.json").read_text(encoding="utf-8"))
        if not isinstance(manifest, dict) or manifest.get("name") != name:
            raise ValueError(name)
        version = manifest.get("version")
        if not isinstance(version, str) or not version:
            raise ValueError(name)
        dependencies: dict[str, bool] = {}
        if name == "textlint":
            return package_dir.resolve(), version, dependencies
        peer_metadata = manifest.get("peerDependenciesMeta", {})
        if not isinstance(peer_metadata, dict):
            raise ValueError(name)
        for key in ("dependencies", "peerDependencies", "optionalDependencies"):
            entries = manifest.get(key, {})
            if not isinstance(entries, dict):
                raise ValueError(name)
            for dep in entries:
                if _NODE_PACKAGE_NAME.fullmatch(dep) is None:
                    raise ValueError(name)
                options = peer_metadata.get(dep, {})
                if not isinstance(options, dict):
                    raise ValueError(name)
                dependencies[dep] = key == "optionalDependencies" or (
                    key == "peerDependencies" and options.get("optional") is True
                )
        return package_dir.resolve(), version, dependencies
    return None


def _resolved_package_versions(
    roots: set[tuple[pathlib.Path, str]],
) -> tuple[tuple[str, str], ...] | None:
    pending = [(base, name, False) for base, name in roots]
    seen: set[tuple[pathlib.Path, str]] = set()
    versions: set[tuple[str, str]] = set()
    while pending:
        base, name, optional = pending.pop()
        discovered = _project_package(base, name)
        if discovered is None:
            if optional:
                continue
            return None
        package, version, dependencies = discovered
        versions.add((f"{base.as_posix()}:{name}", version))
        if (package, name) not in seen:
            seen.add((package, name))
            pending.extend((package, dep, optional_dep) for dep, optional_dep in dependencies.items())
    return tuple(sorted(versions))


def _local_textlint_rule_base(
    config: pyfltr.config.model.Config, cwd: pathlib.Path, config_path: pathlib.Path
) -> pathlib.Path | None:
    args = pyfltr.command.invocation.resolve_user_args("textlint", config)
    if not args:
        return config_path.parent
    if len(args) == 2 and args[0] == "--rules-base-directory" and (cwd / args[1]).resolve() == cwd / "node_modules":
        return cwd
    return None


def textlint_rule_versions(request: pyfltr.command.core_.ExecutionRequest) -> tuple[tuple[str, str], ...] | None:
    params = request.params
    cwd = request.cwd or request.ctx.base.start_cwd
    base = cwd.resolve()
    local_bin = base / "node_modules" / ".bin"
    config_path = params.injected_config_path
    if (
        len(params.commandline_prefix) != 1
        or pathlib.Path(params.commandline_prefix[0]).parent != local_bin
        or pathlib.Path(params.commandline_prefix[0]).name not in {"textlint", "textlint.cmd"}
        or config_path is None
        or config_path.suffix in {".js", ".cjs"}
        or params.additional_args
        or request.env.get("NODE_OPTIONS")
        or request.env.get("NODE_PATH")
        or pyfltr.config.model.command_setting(request.ctx.config.values, "textlint", "lint-args", [])
        not in ([], ["--format", "compact"], ["--format", "json"])
        or pyfltr.config.model.command_setting(request.ctx.config.values, "textlint", "fix-args", []) not in ([], ["--fix"])
    ):
        return None
    try:
        resolved_config = config_path.resolve()
        rules_base = _local_textlint_rule_base(request.ctx.config, base, resolved_config)
        if rules_base is None:
            return None
        data = yaml.safe_load(resolved_config.read_text(encoding="utf-8"))
        if (
            not isinstance(data, dict)
            or data.keys() - {"rules", "filters", "plugins"}
            or not isinstance(data.get("rules"), dict)
        ):
            return None
        packages = {"textlint"}
        for key, prefix in (("rules", "textlint-rule-"), ("filters", "textlint-filter-rule-"), ("plugins", "textlint-plugin-")):
            entries = data.get(key, {})
            if not isinstance(entries, dict):
                return None
            for name, options in entries.items():
                if options is False:
                    continue
                if not isinstance(name, str) or _NODE_PACKAGE_NAME.fullmatch(name) is None:
                    return None
                packages.add(_textlint_package_name(name, prefix))
        roots = {(base if name == "textlint" else rules_base, name) for name in packages}
        return _resolved_package_versions(roots)
    except (OSError, RuntimeError, ValueError, yaml.YAMLError):
        return None
