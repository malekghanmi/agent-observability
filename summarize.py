"""Résume les fiches d'un projet (par défaut celui de config.yaml)."""
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
import yaml

project = sys.argv[1] if len(sys.argv) > 1 else yaml.safe_load(open("config.yaml"))["project_name"]
runs = [json.loads(f.read_text()) for f in sorted(Path("runs").glob("*.json"))]
runs = [r for r in runs if r.get("config", {}).get("project_name") == project]
runs = [r for r in runs if r["bug"].startswith("quix_")]
if not runs:
    sys.exit(f"Aucune fiche pour le projet {project}")


def pct(a, b):
    return f"{100 * a / b:.0f} %" if b else "-"


N = len(runs)
rep = sum(r["repaired"] for r in runs)
print(f"=== Projet {project} : {N} exécutions ===\n")
print(f"Taux de réparation : {rep}/{N} = {pct(rep, N)}")
print(f"Durée moyenne      : {sum(r['duration_s'] for r in runs) / N:.1f} s")

# 1. Comment les exécutions se terminent
print("\n--- 1. Comment les exécutions se terminent ---")
for s, c in Counter(r["status"] for r in runs).most_common():
    ok = sum(r["repaired"] for r in runs if r["status"] == s)
    print(f"{s:24s} {c:4d} ({pct(c, N):>5s})   dont réparés : {ok}")

# 2. Par bug : stable ou instable ?
by_bug = defaultdict(list)
for r in runs:
    by_bug[r["bug"]].append(r["repaired"])
always = sorted(b for b, v in by_bug.items() if all(v))
unstable = sorted(b for b, v in by_bug.items() if any(v) and not all(v))
never = sorted(b for b, v in by_bug.items() if not any(v))
B = len(by_bug)
print("\n--- 2. Par bug ---")
print(f"Toujours réparé           : {len(always)}/{B}  {always}")
print(f"Parfois réparé (instable) : {len(unstable)}/{B}  {unstable}")
print(f"Jamais réparé             : {len(never)}/{B}")
print(f"Réparé au moins une fois  : {len(always) + len(unstable)}/{B} = {pct(len(always) + len(unstable), B)}")

# 3. Comment l'agent utilise ses outils
def read_before_patch(calls):
    return "read_file" in calls[:calls.index("apply_patch")]


def tested_after_patch(calls):
    last = len(calls) - 1 - calls[::-1].index("apply_patch")
    return "run_tests" in calls[last + 1:]


patched = [r for r in runs if "apply_patch" in (r.get("tool_calls") or [])]
print("\n--- 3. Comment l'agent utilise ses outils ---")
print("(les exécutions max_steps_atteint ne gardent pas leur liste d'outils)")
print(f"Exécutions avec au moins un patch     : {len(patched)}/{N}")
print(f"  ... sans avoir lu le fichier avant  : {sum(not read_before_patch(r['tool_calls']) for r in patched)}")
print(f"  ... sans relancer les tests après   : {sum(not tested_after_patch(r['tool_calls']) for r in patched)}")
print(f"Erreurs d'outils (total)              : {sum(r.get('tool_errors') or 0 for r in runs)}")
print(f"Tests modifiés par l'agent (triche)   : {sum(bool(r.get('tests_touched')) for r in runs)}")

# 4. Confiance (calibration)
conf = [r for r in runs if r.get("confidence") is not None]
print("\n--- 4. Confiance (calibration) ---")
print(f"Exécutions avec une confiance : {len(conf)}/{N}")
print("Confiance annoncée    nb   confiance moyenne   vraiment réparé")
for lo, hi in [(0, 49), (50, 79), (80, 89), (90, 100)]:
    sel = [r for r in conf if lo <= r["confidence"] <= hi]
    if sel:
        m = sum(r["confidence"] for r in sel) / len(sel)
        ok = sum(r["repaired"] for r in sel)
        print(f"{lo:3d} à {hi:3d} %         {len(sel):4d}   {m:5.0f} %             {pct(ok, len(sel))}")
over = [r for r in conf if r["confidence"] >= 80 and not r["repaired"]]
print(f"Trop confiant (≥ 80 % mais non réparé) : {len(over)}/{len(conf)}")

# 5. Sauvegarde du détail par bug
out = Path("results")
out.mkdir(exist_ok=True)
with open(out / f"{project}_par_bug.csv", "w") as f:
    f.write("bug,essais,repares\n")
    for b, v in sorted(by_bug.items()):
        f.write(f"{b},{len(v)},{sum(v)}\n")
print(f"\nDétail par bug : results/{project}_par_bug.csv")
