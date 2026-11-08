# Interpretable Observability for AI Agents in Software Maintenance

Agent de réparation de bugs (LangChain) instrumenté avec OpenTelemetry,
traces visualisées dans Arize Phoenix.

## Environnement
- GPU : RTX 4090 (24 Go), pilote limité à CUDA 12.9
- Modèle : Qwen/Qwen2.5-7B-Instruct, servi par vLLM 0.32.0 (build cu129)
  (vLLM >= 0.33 n'existe qu'en CUDA 13 : incompatible avec ce pilote)
- Versions exactes : requirements-vllm.txt, requirements-projet.txt

## Installation de vLLM (CUDA 12.9)
    uv pip install vllm==0.32.0 --torch-backend=cu129 \
      --extra-index-url https://wheels.vllm.ai/0.32.0/cu129 \
      --index-strategy unsafe-best-match

## Démarrage
1. Terminal 1 : ./start_vllm.sh      (attendre "Application startup complete")
2. Terminal 2 : ./start_phoenix.sh   (interface sur le port 6006)
3. Terminal 3 : python first_trace.py

## Configuration
Tous les réglages (modèle, température, seed...) sont dans config.yaml.
