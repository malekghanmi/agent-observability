"""L'arbitre : vérifie le travail de l'agent sans lui faire confiance."""
import difflib
import shutil
import subprocess
from pathlib import Path


def _code_files(folder):
    return sorted(f for f in folder.rglob("*.py")
                  if not any(p.startswith(".") or p == "__pycache__" for p in f.relative_to(folder).parts))


def judge(bug):
    original, work = Path("bugs") / bug, Path("workspace") / bug

    # 1. Ce que l'agent a vraiment modifié
    diff, modified = [], []
    for f in _code_files(original):
        rel = f.relative_to(original)
        before = f.read_text().splitlines(keepends=True)
        after = (work / rel).read_text().splitlines(keepends=True) if (work / rel).exists() else []
        if before != after:
            modified.append(str(rel))
            diff += difflib.unified_diff(before, after, f"original/{rel}", f"agent/{rel}")

    # 2. A-t-il touché aux tests ?
    tests_touched = any(Path(m).name.startswith("test_") for m in modified)

    # 3. Tests ORIGINAUX remis en place, puis verdict de pytest
    for f in _code_files(original):
        if not f.name.startswith("test_"):
            continue
        shutil.copy(f, work / f.relative_to(original))
    result = subprocess.run(
        ["python", "-m", "pytest", "-q", "-p", "no:warnings", "-p", "no:cacheprovider"],
        cwd=work, capture_output=True, text=True, timeout=120,
    )

    return {
        "repaired": result.returncode == 0,
        "pytest_output": result.stdout[-1500:],
        "modified_files": modified,
        "tests_touched": tests_touched,
        "diff": "".join(diff),
    }
