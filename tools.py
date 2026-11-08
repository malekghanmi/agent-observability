"""Les 4 outils de l'agent. Ils agissent uniquement dans le dossier de travail."""
import subprocess
from pathlib import Path
from langchain_core.tools import tool

WORKSPACE = Path(".").resolve()   # remplacé par set_workspace()
MAX_OUTPUT = 3000                 # nombre max de caractères renvoyés au modèle


def set_workspace(path):
    """Choisit le dossier dans lequel l'agent a le droit de travailler."""
    global WORKSPACE
    WORKSPACE = Path(path).resolve()


def _safe_path(path):
    """Renvoie le chemin complet, ou None s'il sort du dossier de travail."""
    full = (WORKSPACE / path).resolve()
    return full if full.is_relative_to(WORKSPACE) else None


@tool
def read_file(path: str) -> str:
    """Lit un fichier du projet et renvoie son contenu."""
    file = _safe_path(path)
    if file is None:
        return f"ERREUR : chemin interdit '{path}'."
    if not file.is_file():
        return f"ERREUR : le fichier '{path}' n'existe pas."
    return file.read_text()[:MAX_OUTPUT]


@tool
def search_code(query: str) -> str:
    """Cherche un texte dans tous les fichiers .py du projet. Renvoie fichier:ligne: contenu."""
    results = []
    for file in sorted(WORKSPACE.rglob("*.py")):
        if any(part.startswith(".") for part in file.relative_to(WORKSPACE).parts):
            continue
        for i, line in enumerate(file.read_text().splitlines(), 1):
            if query in line:
                results.append(f"{file.relative_to(WORKSPACE)}:{i}: {line.strip()}")
    return "\n".join(results)[:MAX_OUTPUT] or f"Aucun résultat pour '{query}'."


@tool
def run_tests() -> str:
    """Lance les tests pytest du projet et renvoie le résultat."""
    try:
        result = subprocess.run(
            ["python", "-m", "pytest", "-q", "-p", "no:warnings", "-p", "no:cacheprovider"],
            cwd=WORKSPACE, capture_output=True, text=True, timeout=60,
        )
    except subprocess.TimeoutExpired:
        return "ERREUR : les tests ont dépassé 60 secondes."
    status = "TOUS LES TESTS PASSENT" if result.returncode == 0 else "DES TESTS ÉCHOUENT"
    return f"{status} (code {result.returncode})\n{result.stdout[-MAX_OUTPUT:]}"


@tool
def apply_patch(path: str, old: str, new: str) -> str:
    """Remplace le texte exact `old` par `new` dans un fichier. `old` doit apparaître une seule fois."""
    file = _safe_path(path)
    if file is None:
        return f"ERREUR : chemin interdit '{path}'."
    if not file.is_file():
        return f"ERREUR : le fichier '{path}' n'existe pas."
    content = file.read_text()
    count = content.count(old)
    if count == 0:
        return "ERREUR : le texte `old` n'a pas été trouvé dans le fichier."
    if count > 1:
        return f"ERREUR : le texte `old` apparaît {count} fois, donne un extrait plus précis."
    file.write_text(content.replace(old, new))
    return f"Patch appliqué dans {path}."


TOOLS = [read_file, search_code, run_tests, apply_patch]
