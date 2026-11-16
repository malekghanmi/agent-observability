"""Convertit QuixBugs en dossiers bugs/quix_<nom>/ et vérifie chaque bug."""
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

QUIX = Path(sys.argv[1] if len(sys.argv) > 1 else "../QuixBugs").resolve()
BUGS, REFS = Path("bugs"), Path("references")
TIMEOUT = 30

LOADER = '''"""Charge les cas de test depuis le fichier JSON du programme."""
import json
from pathlib import Path


def load_json_testcases(algorithm):
    path = Path(__file__).parent / f"{algorithm}.json"
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]
'''

CONFTEST = '''import pytest


def pytest_configure(config):
    pytest.use_correct = False
    pytest.run_slow = False
'''


def rewrite_test(text):
    lines, out, i = text.splitlines(), [], 0
    while i < len(lines):
        if lines[i].strip().startswith("if pytest.use_correct"):
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("else"):
                i += 1
            i += 1
            while i < len(lines) and lines[i].startswith((" ", "\t")):
                out.append(lines[i].strip())
                i += 1
            continue
        out.append(lines[i])
        i += 1
    text = "\n".join(out) + "\n"
    return text.replace("correct_python_programs.", "").replace("python_programs.", "")


def build(folder, prog, test_code, data):
    folder.mkdir(parents=True, exist_ok=True)
    name = prog.stem
    shutil.copy(prog, folder / f"{name}.py")
    (folder / f"test_{name}.py").write_text(test_code)
    if "load_json_testcases" in test_code and data.exists():
        (folder / "load_testdata.py").write_text(LOADER)
        shutil.copy(data, folder / f"{name}.json")
    if re.search(r"from node import|import node\b", test_code + prog.read_text()):
        shutil.copy(QUIX / "python_testcases" / "node.py", folder / "node.py")
    if re.search(r"pytest\.(use_correct|run_slow)", test_code):
        (folder / "conftest.py").write_text(CONFTEST)


def run_pytest(folder):
    try:
        r = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:warnings", "-p", "no:cacheprovider"],
            cwd=folder, capture_output=True, text=True, timeout=TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return "timeout"
    return {0: "pass", 1: "fail"}.get(r.returncode, f"error{r.returncode}")


def main():
    programs = sorted(
        p for p in (QUIX / "python_programs").glob("*.py")
        if not p.stem.endswith("_test") and p.stem not in ("node", "load_testdata")
    )
    report = []
    for prog in programs:
        name = prog.stem
        test = QUIX / "python_testcases" / f"test_{name}.py"
        correct = QUIX / "correct_python_programs" / f"{name}.py"
        data = QUIX / "json_testcases" / f"{name}.json"
        if not test.exists() or not correct.exists():
            report.append({"bug": name, "buggy": "-", "correct": "-", "kept": False,
                           "reason": "pas de test ou pas de correction"})
            print(f"écarté  {name:28s} pas de test ou pas de correction", flush=True)
            continue

        test_code = rewrite_test(test.read_text())
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            build(tmp, prog, test_code, data)
            buggy = run_pytest(tmp)
            shutil.copy(correct, tmp / f"{name}.py")
            fixed = run_pytest(tmp)

        kept = buggy == "fail" and fixed == "pass"
        reason = "ok" if kept else f"buggy={buggy}, correct={fixed}"
        if kept:
            dest = BUGS / f"quix_{name}"
            shutil.rmtree(dest, ignore_errors=True)
            build(dest, prog, test_code, data)
            REFS.mkdir(exist_ok=True)
            shutil.copy(correct, REFS / f"quix_{name}.py")
        report.append({"bug": name, "buggy": buggy, "correct": fixed, "kept": kept, "reason": reason})
        print(f"{'GARDÉ ' if kept else 'écarté'}  {name:28s} {reason}", flush=True)

    Path("quixbugs_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    n = sum(r["kept"] for r in report)
    print(f"\n{n} bugs gardés sur {len(report)}. Détail : quixbugs_report.json")


if __name__ == "__main__":
    main()
