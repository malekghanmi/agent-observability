"""L'agent de réparation de bugs, instrumenté avec OpenTelemetry."""
import re
import shutil
import uuid
from pathlib import Path
import yaml
from phoenix.otel import register
from openinference.instrumentation.langchain import LangChainInstrumentor
from langchain_openai import ChatOpenAI
from langchain.agents import create_agent
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.errors import GraphRecursionError
from tools import TOOLS, set_workspace

cfg = yaml.safe_load(open("config.yaml"))

tracer_provider = register(project_name=cfg["project_name"], endpoint=cfg["phoenix_endpoint"])
LangChainInstrumentor().instrument(tracer_provider=tracer_provider)

SYSTEM_PROMPT = Path(f"prompts/{cfg['prompt_version']}.txt").read_text().strip()
MAX_RETRIES = cfg.get("format_retries", 0)   # 0 = comportement de la v1
TASK = "Les tests de ce projet échouent. Trouve et répare le bug."
FEEDBACK = ("Ton dernier appel d'outil n'a pas été reconnu, car il était mal écrit. "
            "Réécris-le correctement : un seul outil, arguments en JSON valide avec des guillemets doubles.")


def looks_like_tool_call(text):
    return "tool_call" in text or '"arguments"' in text


def classify(final, confidence):
    if looks_like_tool_call(final):
        return "appel_outil_mal_forme"
    if confidence is None:
        return "format_invalide"
    return "termine"


def run_agent(bug):
    # 1. Copie fraîche du bug
    workspace = f"workspace/{bug}"
    shutil.rmtree(workspace, ignore_errors=True)
    shutil.copytree(f"bugs/{bug}", workspace,
                    ignore=shutil.ignore_patterns(".ipynb_checkpoints", "__pycache__"))
    set_workspace(workspace)

    # 2. Cerveau + outils + boucle, avec une mémoire (checkpointer) pour garder l'historique
    llm = ChatOpenAI(base_url=cfg["base_url"], api_key="pas-besoin", model=cfg["model"],
                     temperature=cfg["temperature"], seed=cfg["seed"])
    agent = create_agent(llm, TOOLS, system_prompt=SYSTEM_PROMPT, checkpointer=InMemorySaver())
    config = {"configurable": {"thread_id": str(uuid.uuid4())},
              "recursion_limit": 2 * cfg["max_steps"] + 1}

    # 3. Boucle, avec une seconde chance si la commande est mal écrite
    status, retries, message = None, 0, TASK
    while True:
        try:
            agent.invoke({"messages": [{"role": "user", "content": message}]}, config=config)
        except GraphRecursionError:
            status = "max_steps_atteint"
            break
        last = str(agent.get_state(config).values["messages"][-1].content)
        if looks_like_tool_call(last) and retries < MAX_RETRIES:
            retries += 1
            message = FEEDBACK
            continue
        break

    # 4. Ce que l'agent a fait et dit (historique gardé même en cas de boucle)
    messages = agent.get_state(config).values["messages"]
    final = str(messages[-1].content)
    match = re.search(r"CONFIANCE:\s*(\d+)", final)
    confidence = int(match.group(1)) if (match and status is None) else None
    if status is None:
        status = classify(final, confidence)

    return {
        "status": status,
        "final": final,
        "confidence": confidence,
        "tool_calls": [tc["name"] for m in messages for tc in (getattr(m, "tool_calls", None) or [])],
        "tool_errors": sum(1 for m in messages if m.type == "tool" and str(m.content).startswith("ERREUR")),
        "format_retries": retries,
        "n_model_calls": sum(1 for m in messages if m.type == "ai"),
        "n_messages": len(messages),
    }


if __name__ == "__main__":
    print(run_agent("toy_add"))
