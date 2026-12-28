"""Regression checks for durable layered-architecture contracts."""

import ast
import os
import subprocess
import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[2] / "src"


def _imports_in(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    return modules


def _is_package_or_child(module: str, package: str) -> bool:
    return module == package or module.startswith(f"{package}.")


def _find_import_violations(source_root: Path) -> list[str]:
    """Return imports that violate the repository's permanent layer rules."""
    rules = {
        "domain": {
            "application", "infrastructure", "interfaces", "kis", "toss",
            "broker", "core", "data", "state", "scheduler", "web",
            "main", "runtime_wiring",
        },
        "application/ports": {
            "application", "infrastructure", "interfaces", "kis", "toss",
            "broker", "core", "data", "state", "scheduler", "web",
            "main", "runtime_wiring",
        },
        "application": {
            "infrastructure", "interfaces", "kis", "toss", "broker", "core",
            "data", "state", "scheduler", "web",
            "main", "runtime_wiring",
        },
        "infrastructure": {"application", "interfaces", "main", "runtime_wiring"},
        "interfaces": {
            "infrastructure", "kis", "toss", "broker", "data", "state",
            "main", "runtime_wiring",
        },
        "infrastructure/kis/kis_api": {
            "application", "domain", "infrastructure", "interfaces", "broker", "core",
            "data", "state", "scheduler", "toss", "web",
            "main", "runtime_wiring",
        },
    }
    violations = []
    for relative_root, forbidden in rules.items():
        package_root = source_root / relative_root
        if not package_root.exists():
            continue
        for path in package_root.rglob("*.py"):
            relative_path = path.relative_to(source_root).as_posix()
            if relative_root == "application" and relative_path.startswith("application/ports/"):
                continue
            for module in _imports_in(path):
                if (
                    relative_root == "infrastructure/kis/kis_api"
                    and _is_package_or_child(module, "infrastructure.kis.kis_api")
                ):
                    continue
                if (
                    relative_root == "application/ports"
                    and _is_package_or_child(module, "application.ports")
                ):
                    continue
                if (
                    relative_root == "infrastructure"
                    and _is_package_or_child(module, "application.ports")
                ):
                    continue
                if any(_is_package_or_child(module, package) for package in forbidden):
                    violations.append(f"{relative_path}: {module}")

    runtime_wiring_path = source_root / "runtime_wiring.py"
    if runtime_wiring_path.exists():
        for module in _imports_in(runtime_wiring_path):
            if _is_package_or_child(module, "main"):
                violations.append(f"runtime_wiring.py: {module}")
    return sorted(violations)


def _run_import_check(tmp_path: Path, code: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["HOME"] = str(tmp_path)
    env["PYTHONPATH"] = str(SRC_DIR)
    return subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def test_layer_import_rules_are_enforced():
    assert _find_import_violations(SRC_DIR) == []


def test_import_violation_reports_the_importing_path(tmp_path):
    source_root = tmp_path / "src"
    package = source_root / "domain" / "strategy"
    package.mkdir(parents=True)
    (package / "rules.py").write_text("from broker import kis_broker\n", encoding="utf-8")

    assert _find_import_violations(source_root) == ["domain/strategy/rules.py: broker"]


def test_composition_root_reverse_imports_are_rejected(tmp_path):
    source_root = tmp_path / "src"
    for rel, code in (
        ("main.py", "import runtime_wiring\n"),
        ("runtime_wiring.py", "import main\n"),
        ("application/service.py", "import runtime_wiring\n"),
        ("infrastructure/adapter.py", "from runtime_wiring import build_web_app\n"),
        ("interfaces/telegram/handler.py", "import main\n"),
    ):
        path = source_root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(code, encoding="utf-8")

    assert _find_import_violations(source_root) == [
        "application/service.py: runtime_wiring",
        "infrastructure/adapter.py: runtime_wiring",
        "interfaces/telegram/handler.py: main",
        "runtime_wiring.py: main",
    ]


def test_vendor_kis_import_does_not_load_application_owned_packages(tmp_path):
    result = _run_import_check(
        tmp_path,
        """
import sys
import infrastructure.kis.kis_api.kis_auth
for prefix in ("application", "broker", "core", "data", "domain", "interfaces", "state", "toss"):
    assert not any(name == prefix or name.startswith(prefix + ".") for name in sys.modules)
""",
    )

    assert result.returncode == 0, result.stderr


def test_domain_and_port_imports_do_not_load_runtime_dependencies(tmp_path):
    result = _run_import_check(
        tmp_path,
        """
import sys
import application.ports
import domain.portfolio
import domain.strategy
for prefix in ("kis", "toss", "telegram", "fastapi", "core"):
    assert not any(name == prefix or name.startswith(prefix + ".") for name in sys.modules)
""",
    )

    assert result.returncode == 0, result.stderr


def _collect_runtime_import_graph(source_root: Path) -> dict[str, set[str]]:
    """Build a module-level runtime import graph (top-level + deferred, excluding TYPE_CHECKING)."""
    exclude_prefixes = ("infrastructure.kis.kis_api",)
    files: dict[str, Path] = {}
    for path in sorted(source_root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        parts = list(path.relative_to(source_root).with_suffix("").parts)
        mod = ".".join(parts[:-1]) if parts[-1] == "__init__" else ".".join(parts)
        if any(_is_package_or_child(mod, ex) for ex in exclude_prefixes):
            continue
        files[mod] = path

    all_mods = set(files)
    packages = {
        ".".join(mod.split(".")[:i])
        for mod in all_mods
        for i in range(1, len(mod.split(".")))
    }

    def resolve(name: str) -> str | None:
        if not name:
            return None
        if any(_is_package_or_child(name, ex) for ex in exclude_prefixes):
            return None
        if name in all_mods or name in packages:
            return name
        parts = name.split(".")
        for i in range(len(parts) - 1, 0, -1):
            candidate = ".".join(parts[:i])
            if candidate in all_mods:
                return candidate
        return None

    edges: dict[str, set[str]] = {mod: set() for mod in all_mods}

    for mod, path in files.items():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        pkg_parts = mod.split(".") if path.name == "__init__.py" else mod.split(".")[:-1]

        def walk(node: ast.AST, in_tc: bool = False) -> None:
            if isinstance(node, ast.If):
                is_tc = (
                    isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING"
                ) or (
                    isinstance(node.test, ast.Attribute)
                    and node.test.attr == "TYPE_CHECKING"
                )
                for child in node.body:
                    walk(child, in_tc=in_tc or is_tc)
                for child in node.orelse:
                    walk(child, in_tc=in_tc)
                return
            if not in_tc:
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        target = resolve(alias.name)
                        if target and target != mod:
                            edges[mod].add(target)
                elif isinstance(node, ast.ImportFrom):
                    base = node.module or ""
                    if node.level > 0:
                        up = (
                            pkg_parts[: len(pkg_parts) - (node.level - 1)]
                            if node.level - 1 <= len(pkg_parts)
                            else []
                        )
                        base = ".".join(up + ([base] if base else []))
                    for alias in node.names:
                        full = f"{base}.{alias.name}" if base else alias.name
                        target = resolve(full) or resolve(base)
                        if target and target != mod:
                            edges[mod].add(target)
            for child in ast.iter_child_nodes(node):
                if not isinstance(node, ast.If):
                    walk(child, in_tc=in_tc)

        walk(tree)

    return edges


def _find_strongly_connected_components(graph: dict[str, set[str]]) -> list[list[str]]:
    """Return sorted non-trivial strongly connected components (import cycles)."""
    index = 0
    stack: list[str] = []
    on_stack: set[str] = set()
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    sccs: list[list[str]] = []
    nodes = set(graph) | {target for targets in graph.values() for target in targets}

    def strongconnect(node: str) -> None:
        nonlocal index
        indices[node] = index
        lowlink[node] = index
        index += 1
        stack.append(node)
        on_stack.add(node)
        for neighbor in graph.get(node, ()):
            if neighbor not in indices:
                strongconnect(neighbor)
                lowlink[node] = min(lowlink[node], lowlink[neighbor])
            elif neighbor in on_stack:
                lowlink[node] = min(lowlink[node], indices[neighbor])
        if lowlink[node] == indices[node]:
            component: list[str] = []
            while True:
                member = stack.pop()
                on_stack.remove(member)
                component.append(member)
                if member == node:
                    break
            if len(component) > 1:
                sccs.append(sorted(component))

    for node in sorted(nodes):
        if node not in indices:
            strongconnect(node)
    return sorted(sccs)


def test_infrastructure_rejects_concrete_application_service_imports(tmp_path):
    source_root = tmp_path / "src"
    infra = source_root / "infrastructure" / "broker"
    infra.mkdir(parents=True)
    (infra / "adapter.py").write_text(
        "from application.ports.contracts import BrokerOrderEvent\n"
        "from application.order_lifecycle_service import OrderLifecycleService\n",
        encoding="utf-8",
    )

    assert _find_import_violations(source_root) == [
        "infrastructure/broker/adapter.py: application.order_lifecycle_service"
    ]


def test_no_runtime_module_or_package_import_cycles():
    graph = _collect_runtime_import_graph(SRC_DIR)
    assert _find_strongly_connected_components(graph) == []

    def pkg2(mod: str) -> str:
        parts = mod.split(".")
        return ".".join(parts[:2]) if len(parts) >= 2 else parts[0]

    package_graph: dict[str, set[str]] = {}
    for src_mod, targets in graph.items():
        src_pkg = pkg2(src_mod)
        package_graph.setdefault(src_pkg, set())
        for dst_mod in targets:
            dst_pkg = pkg2(dst_mod)
            if src_pkg != dst_pkg:
                package_graph[src_pkg].add(dst_pkg)

    assert _find_strongly_connected_components(package_graph) == []


def test_infrastructure_contains_no_telegram_html_markup():
    infra_root = SRC_DIR / "infrastructure"
    html_markers = ("<b>", "</b>", "<code>", "</code>", "<i>", "</i>")
    offenders: list[str] = []
    for path in sorted(infra_root.rglob("*.py")):
        rel = path.relative_to(SRC_DIR).as_posix()
        if rel.startswith("infrastructure/kis/kis_api/"):
            continue
        text = path.read_text(encoding="utf-8")
        if any(marker in text for marker in html_markers):
            offenders.append(rel)
    assert offenders == []
