#!/bin/bash
source ~/agent-env.sh
source $WORK/venvs/vllm/bin/activate
mkdir -p $WORK/logs
vllm serve Qwen/Qwen2.5-7B-Instruct \
  --port 8000 --max-model-len 8192 --gpu-memory-utilization 0.85 \
  --seed 42 --enable-auto-tool-choice --tool-call-parser hermes \
  2>&1 | tee -a $WORK/logs/vllm.log
