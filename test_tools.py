"""Teste les 4 outils à la main, sans modèle."""
import shutil
from tools import set_workspace, read_file, search_code, run_tests, apply_patch

shutil.rmtree("workspace/toy_add", ignore_errors=True)
shutil.copytree("bugs/toy_add", "workspace/toy_add",
                ignore=shutil.ignore_patterns(".ipynb_checkpoints", "__pycache__"))
set_workspace("workspace/toy_add")

print("=== read_file ===")
print(read_file.invoke({"path": "calculator.py"}))
print("=== search_code ===")
print(search_code.invoke({"query": "def add"}))
print("=== run_tests (avant) ===")
print(run_tests.invoke({}))
print("=== apply_patch ===")
print(apply_patch.invoke({"path": "calculator.py", "old": "return a - b", "new": "return a + b"}))
print("=== run_tests (après) ===")
print(run_tests.invoke({}))
print("=== sécurité : sortir du dossier ===")
print(read_file.invoke({"path": "../../config.yaml"}))
