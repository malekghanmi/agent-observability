"""L'agent de réparation de bugs, instrumenté avec OpenTelemetry."""
import re
import shutil
import yaml
from phoenix.otel import register
from openinference.instrumentation.langchain import LangChainInstrumentor
from langchain_openai import ChatOpenAI
from langchain.agents import create_agent
from tools import TOOLS, set_workspace

cfg = yaml.safe_load(open("config.yaml"))

# Traces vers Phoenix (avant toute utilisation de LangChain)
tracer_provider = register(project_name=cfg["project_name"], endpoint=cfg["phoenix_endpoint"])
LangChainInstrumentor().instrument(tracer_provider=tracer_provider)

SYSTEM_PROMPT = """Tu es un agent qui répare des bugs dans un projet Python.
Méthode :
1. Lance run_tests pour voir quels tests échouent.
2. Lis les fichiers concernés avec read_file (ou trouve-les avec search_code).
3. Corrige le code source avec apply_patch. Ne modifie JAMAIS les fichiers de test.
4. Relance run_tests pour vérifier. Recommence si des tests échouent encore.
Quand tu as fini, réponds exactement dans ce format :
EXPLICATION: <ce que tu as modifié et pourquoi>
CONFIANCE: <nombre entre 0 et 100>"""


def run_agent(bug):
    # 1. Copie fraîche du bug : l'agent ne touche jamais l'original
    workspace = f"workspace/{bug}"
    shutil.rmtree(workspace, ignore_errors=True)
    shutil.copytree(f"bugs/{bug}", workspace,
                    ignore=shutil.ignore_patterns(".ipynb_checkpoints", "__pycache__"))
    set_workspace(workspace)

    # 2. Le cerveau (vLLM) + les outils + la boucle
    llm = ChatOpenAI(base_url=cfg["base_url"], api_key="pas-besoin", model=cfg["model"],
                     temperature=cfg["temperature"], seed=cfg["seed"])
    agent = create_agent(llm, TOOLS, system_prompt=SYSTEM_PROMPT)

    # 3. Lancer la boucle (limitée par max_steps)
    result = agent.invoke(
        {"messages": [{"role": "user", "content": "Les tests de ce projet échouent. Trouve et répare le bug."}]},
        config={"recursion_limit": 2 * cfg["max_steps"] + 1},
    )

    # 4. Récupérer l'explication et la confiance
    final = result["messages"][-1].content
    match = re.search(r"CONFIANCE:\s*(\d+)", final)
    confidence = int(match.group(1)) if match else None
    return final, confidence


if __name__ == "__main__":
    final, confidence = run_agent("toy_add")
    print("=== Réponse finale de l'agent ===")
    print(final)
    print("Confiance extraite :", confidence)
