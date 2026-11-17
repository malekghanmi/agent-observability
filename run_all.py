"""Lance l'agent sur tous les bugs QuixBugs, plusieurs fois chacun.
Si on le relance, il saute les essais déjà faits pour ce projet."""
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path
import yaml

cfg = yaml.safe_load(open("config.yaml"))
bugs = sorted(p.name for p in Path("bugs").iterdir() if p.is_dir() and p.name.startswith("quix_"))
n = cfg["runs_per_bug"]

# Compter les essais déjà faits pour CE projet (ex. baseline-v1)
done = Counter()
for f in Path("runs").glob("*.json") if Path("runs").exists() else []:
    rec = json.loads(f.read_text())
    if rec.get("config", {}).get("project_name") == cfg["project_name"]:
        done[rec["bug"]] += 1

todo = [(bug, k) for bug in bugs for k in range(done[bug], n)]
print(f"Projet {cfg['project_name']} : {sum(min(done[b], n) for b in bugs)} essais déjà faits, "
      f"{len(todo)} à faire.\n", flush=True)

for i, (bug, k) in enumerate(todo, 1):
    print(f"[{i}/{len(todo)}] {bug} (essai {k + 1}/{n})", flush=True)
    r = subprocess.run([sys.executable, "run_one.py", bug], capture_output=True, text=True)
    if r.returncode == 0:
        keep = [l.split(":", 1)[1].strip() for l in r.stdout.splitlines()
                if l.startswith(("Statut", "Confiance", "Réparé"))]
        print("   " + " | ".join(keep), flush=True)
    else:
        last = (r.stderr.strip().splitlines() or ["erreur inconnue"])[-1]
        print("   PLANTAGE : " + last, flush=True)

print("\nTerminé. Les fiches sont dans runs/.")
