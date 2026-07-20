"""Guard the Lambda image's Python packaging.

A Phase-C deploy shipped a Lambda that crashed on startup with
`ModuleNotFoundError: No module named 'quotas'`: app.py imported quotas, but
the Dockerfile's hand-maintained `COPY app.py storage.py storage_s3.py ./`
never listed quotas.py. These tests fail in CI/dev (where every module is
present) if the Dockerfile would omit any module the app actually needs, so
the gap is caught before a deploy instead of in production.
"""
import ast
import re
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parent.parent
DOCKERFILE = SERVER_DIR / "Dockerfile"


def _local_top_level_modules() -> set[str]:
    """Every top-level server module reachable by import from app.py (BFS over
    `import X` / `from X import ...` where X.py exists as a sibling of app.py)."""
    reachable: set[str] = set()
    queue = ["app"]
    while queue:
        mod = queue.pop()
        if mod in reachable:
            continue
        path = SERVER_DIR / f"{mod}.py"
        if not path.exists():
            continue
        reachable.add(mod)
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    queue.append(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                queue.append(node.module.split(".")[0])
    return reachable


def _copied_py_modules() -> tuple[set[str], bool]:
    """Parse the Dockerfile's `COPY ... ./` lines for top-level .py files.
    Returns (explicitly-named modules, whether a `*.py` glob is used)."""
    named: set[str] = set()
    glob = False
    for line in DOCKERFILE.read_text().splitlines():
        m = re.match(r"\s*COPY\s+(.+?)\s+\./?\s*$", line)
        if not m:
            continue
        for token in m.group(1).split():
            if token == "*.py":
                glob = True
            elif token.endswith(".py"):
                named.add(token[:-3])
    return named, glob


def test_dockerfile_packages_every_module_app_needs():
    needed = _local_top_level_modules()
    assert "quotas" in needed and "app" in needed  # sanity: BFS actually ran
    named, glob = _copied_py_modules()
    if glob:
        return  # `COPY *.py` includes every sibling module -- complete by construction
    missing = needed - named
    assert not missing, (
        f"server/Dockerfile does not COPY these modules the app imports: {sorted(missing)}. "
        f"Add them to a COPY line (or use `COPY *.py ./`)."
    )
