"""Charge les cas de test depuis le fichier JSON du programme."""
import json
from pathlib import Path


def load_json_testcases(algorithm):
    path = Path(__file__).parent / f"{algorithm}.json"
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]
