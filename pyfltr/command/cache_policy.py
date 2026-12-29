from __future__ import annotations

import json
import pathlib
import subprocess
import typing

import pyfltr.command.core_
import pyfltr.command.invocation
import pyfltr.config.model
import pyfltr.executable

_EXTERNAL_REF_ARGS: frozenset[str] = frozenset({"--config", "--ignore-path"})


class CacheStore(typing.Protocol):
    def compute_key(
        self,
        *,
        command: str,
        commandline: list[str],
        fix_stage: bool,
        rule_versions: tuple[tuple[str, str], ...] = (),
        exclude_fence_under: tuple[str, ...] | None = None,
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


_NODE_PACKAGE_PROBE = r"""
import {createRequire, isBuiltin} from "node:module";
import fs from "node:fs";
import path from "node:path";
import {fileURLToPath, pathToFileURL} from "node:url";
const {base, configPath, explicitBase} = JSON.parse(fs.readFileSync(0, "utf8"));
const origin = path.join(base, "__pyfltr__.cjs");
const modules = path.join(base, "node_modules");
const coreEntry = createRequire(origin).resolve("textlint");
const loader = createRequire(coreEntry).resolve("@textlint/config-loader");
const loaderRequire = createRequire(loader);
const {rcFile} = loaderRequire("rc-config-loader");
const {TextLintModuleResolver} = loaderRequire("./textlint-module-resolver.js");
const {isPresetRuleKey} = loaderRequire("./config-util.js");
const resolver = new TextLintModuleResolver({rulesBaseDirectory: explicitBase ? modules : undefined});
if ([".js", ".cjs"].some(ext => fs.existsSync(configPath + ext))) throw Error(configPath);
const result = rcFile("textlint", {
    cwd: base, configFileName: configPath, defaultExtension: [".json", ".yaml", ".yml"]
});
const isMapping = value => value !== null && typeof value === "object" && !Array.isArray(value);
const data = result?.config;
if (result?.filePath !== configPath || !isMapping(data) || !isMapping(data.rules) ||
    Object.keys(data).some(key => !["rules", "filters", "plugins"].includes(key))) {
    throw Error(configPath);
}
const known = new Set();
const versions = [["node", process.versions.node]];
const absent = new Set(["MODULE_NOT_FOUND", "ERR_MODULE_NOT_FOUND", "ERR_PACKAGE_PATH_NOT_EXPORTED"]);
function referencesFile(value) {
    if (typeof value === "string" && value) {
        if (process.platform === "win32" && /^[/\\]{2}/.test(value)) return true;
        return [base, path.dirname(configPath)].some(dir =>
            fs.statSync(path.resolve(dir, value), {throwIfNoEntry: false})?.isFile());
    }
    return value !== null && typeof value === "object" && Object.values(value).some(referencesFile);
}
function resolveDependencyEntries(origin, name) {
    const entries = new Set();
    try {
        entries.add(createRequire(origin).resolve(name));
    } catch (error) {
        if (!absent.has(error.code)) throw error;
    }
    try {
        const url = import.meta.resolve(name, pathToFileURL(origin).href);
        const entry = fileURLToPath(url);
        if (!fs.existsSync(entry)) throw Error(entry);
        entries.add(entry);
    } catch (error) {
        if (!absent.has(error.code)) throw error;
    }
    return entries;
}
function resolvePackageManifest(origin, name) {
    const segments = name.split("/");
    const startDirs = [];
    const originDir = path.dirname(origin);
    if (fs.existsSync(origin)) {
        startDirs.push(path.dirname(fs.realpathSync(origin)));
    } else if (fs.existsSync(originDir)) {
        startDirs.push(fs.realpathSync(originDir));
    }
    if (!startDirs.includes(originDir)) startDirs.push(originDir);
    for (const startDir of startDirs) {
        let dir = startDir;
        while (true) {
            const candidate = path.join(dir, "node_modules", ...segments, "package.json");
            if (fs.existsSync(candidate)) {
                const realPkg = fs.realpathSync(candidate);
                const data = JSON.parse(fs.readFileSync(realPkg, "utf8"));
                if (data.name === name && typeof data.version === "string" && data.version) {
                    return {pkgPath: realPkg, pkgDir: path.dirname(realPkg), manifest: data};
                }
            }
            const parent = path.dirname(dir);
            if (parent === dir) break;
            dir = parent;
        }
    }
    return null;
}
function isTypeDeclarationTarget(value) {
    if (typeof value === "string") return /\.d\.[cm]?ts$/.test(value);
    if (Array.isArray(value)) return value.length > 0 && value.every(isTypeDeclarationTarget);
    if (isMapping(value)) {
        const values = Object.values(value);
        return values.length > 0 && values.every(isTypeDeclarationTarget);
    }
    return false;
}
function isTypesOnlyPackage(manifest, pkgDir) {
    if (typeof manifest.main === "string" && manifest.main.trim() !== "") return false;
    if (typeof manifest.module === "string" && manifest.module.trim() !== "") return false;
    if (["index.js", "index.cjs", "index.mjs"].some(file => fs.existsSync(path.join(pkgDir, file)))) return false;
    if (Object.hasOwn(manifest, "exports")) return isTypeDeclarationTarget(manifest.exports);
    const hasTypes = (typeof manifest.types === "string" && manifest.types.trim() !== "") ||
        (typeof manifest.typings === "string" && manifest.typings.trim() !== "");
    return hasTypes || fs.existsSync(path.join(pkgDir, "index.d.ts"));
}
function hasSubpathExports(manifest) {
    return isMapping(manifest.exports) && Object.keys(manifest.exports).some(key => key.startsWith("./"));
}
const pending = [[origin, "textlint", false, coreEntry]];
function enqueueDependencies(originEntry, manifest) {
    for (const key of ["dependencies", "peerDependencies", "optionalDependencies"]) {
        for (const dep of Object.keys(manifest[key] || {})) {
            const isOptional = key === "optionalDependencies" ||
                (key === "peerDependencies" && manifest.peerDependenciesMeta?.[dep]?.optional === true);
            pending.push([originEntry, dep, isOptional, null]);
        }
    }
}
for (const [key, resolve] of [
    ["rules", name => isPresetRuleKey(name) ? resolver.resolvePresetPackageName(name) : resolver.resolveRulePackageName(name)],
    ["filters", name => resolver.resolveFilterRulePackageName(name)],
    ["plugins", name => resolver.resolvePluginPackageName(name)]
]) {
    if (!Object.hasOwn(data, key)) continue;
    const entries = data[key];
    if (!isMapping(entries)) throw Error(key);
    for (const [name, options] of Object.entries(entries)) {
        if (key === "rules" && !options) continue;
        if (referencesFile(options)) throw Error(name);
        if (!/^(?:@[a-z0-9_.-]+\/)?[a-z0-9_][a-z0-9_.-]*$/.test(name)) throw Error(name);
        const {filePath, moduleName} = resolve(name);
        if (!path.isAbsolute(filePath)) throw Error(name);
        pending.push([loader, moduleName, false, filePath]);
    }
}

while (pending.length) {
    const [origin, name, optional, resolvedEntry] = pending.pop();
    if (isBuiltin(name)) continue;
    if (resolvedEntry === null) {
        const entries = resolveDependencyEntries(origin, name);
        if (!entries.size) {
            const resolved = resolvePackageManifest(origin, name);
            if (resolved === null) {
                if (!optional) throw Error(name);
                continue;
            }
            const {pkgPath, pkgDir, manifest} = resolved;
            if (isTypesOnlyPackage(manifest, pkgDir)) {
                versions.push([origin + ":" + name, manifest.version + ":types:" + pkgPath]);
                continue;
            }
            if (hasSubpathExports(manifest)) {
                versions.push([origin + ":" + name, manifest.version + ":" + pkgPath]);
                if (!known.has(pkgPath)) {
                    known.add(pkgPath);
                    enqueueDependencies(pkgPath, manifest);
                }
                continue;
            }
            if (!optional) throw Error(name);
            continue;
        }
        for (const entry of entries) pending.push([origin, name, optional, entry]);
        continue;
    }
    const entry = resolvedEntry;
    let base = path.dirname(entry);
    let manifest;
    while (true) {
        const file = path.join(base, "package.json");
        if (fs.existsSync(file)) {
            const data = JSON.parse(fs.readFileSync(file, "utf8"));
            if (data.name === name) {
                manifest = data;
                break;
            }
        }
        if (path.dirname(base) === base) throw Error(name);
        base = path.dirname(base);
    }
    if (typeof manifest.version !== "string" || !manifest.version) throw Error(name);
    versions.push([origin + ":" + name, manifest.version + ":" + entry]);
    if (name === "textlint") {
        if (!explicitBase) {
            const relative = path.relative(modules, base);
            if (relative.startsWith("..") || path.isAbsolute(relative)) throw Error(name);
        }
        continue;
    }
    if (known.has(entry)) continue;
    known.add(entry);
    enqueueDependencies(entry, manifest);
}
process.stdout.write(JSON.stringify(versions));
"""


def _resolved_package_versions(
    config_path: pathlib.Path, base: pathlib.Path, request: pyfltr.command.core_.ExecutionRequest, *, explicit_base: bool
) -> tuple[tuple[str, str], ...] | None:
    payload = {"base": str(base), "configPath": str(config_path), "explicitBase": explicit_base}
    try:
        proc = subprocess.run(
            pyfltr.executable.launch_arguments(
                ["node", "--experimental-import-meta-resolve", "--input-type=module", "-e", _NODE_PACKAGE_PROBE], request.env
            ),
            input=json.dumps(payload),
            capture_output=True,
            encoding="utf-8",
            errors="strict",
            cwd=request.cwd,
            env=request.env,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0:
            versions = json.loads(proc.stdout)
            return tuple(sorted((name, version) for name, version in versions))
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return None


def _local_textlint_rule_base(config: pyfltr.config.model.Config, cwd: pathlib.Path) -> bool | None:
    args = pyfltr.command.invocation.resolve_user_args("textlint", config)
    if not args:
        return False
    if len(args) == 2 and args[0] == "--rules-base-directory" and (cwd / args[1]).resolve() == cwd / "node_modules":
        return True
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
        or (config_path.name != ".textlintrc" and config_path.suffix not in {".json", ".yaml", ".yml"})
        or params.additional_args
        or request.env.get("NODE_OPTIONS")
        or request.env.get("NODE_PATH")
        or pyfltr.config.model.command_setting(request.ctx.config.values, "textlint", "lint-args", [])
        not in ([], ["--format", "compact"], ["--format", "json"])
        or pyfltr.config.model.command_setting(request.ctx.config.values, "textlint", "fix-args", []) not in ([], ["--fix"])
    ):
        return None
    try:
        explicit_base = _local_textlint_rule_base(request.ctx.config, base)
        if explicit_base is None:
            return None
        return _resolved_package_versions(config_path.absolute(), base, request, explicit_base=explicit_base)
    except (OSError, RuntimeError, ValueError):
        return None
