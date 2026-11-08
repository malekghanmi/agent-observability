import yaml
from phoenix.otel import register
from openinference.instrumentation.langchain import LangChainInstrumentor
from langchain_openai import ChatOpenAI

# 1. Lire la configuration
cfg = yaml.safe_load(open("config.yaml"))

# 2. Brancher OpenTelemetry : les traces partent vers Phoenix
tracer_provider = register(
    project_name=cfg["project_name"],
    endpoint=cfg["phoenix_endpoint"],
)
LangChainInstrumentor().instrument(tracer_provider=tracer_provider)

# 3. Connecter LangChain à vLLM (format OpenAI)
llm = ChatOpenAI(
    base_url=cfg["base_url"],
    api_key="pas-besoin",
    model=cfg["model"],
    temperature=cfg["temperature"],
    seed=cfg["seed"],
)

# 4. Poser une question : cet appel devient une trace
reponse = llm.invoke("Explique en une phrase ce qu'est un bug logiciel.")
print(reponse.content)
