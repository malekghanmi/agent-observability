"""Lance l'agent sur un bug, le juge, et sauvegarde la fiche dans runs/."""
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from agent import run_agent, cfg, SYSTEM_PROMPT
from judge import judge

bug = sys.argv[1] if len(sys.argv) > 1 else "toy_add"

start = time.time()
agent_result = run_agent(bug)
duration = round(time.time() - start, 2)
verdict = judge(bug)

record = {
    "timestamp": datetime.now().isoformat(timespec="seconds"),
    "bug": bug,
    "config": cfg,
    "system_prompt": SYSTEM_PROMPT,
    "duration_s": duration,
    **agent_result,
    **verdict,
}

Path("runs").mkdir(exist_ok=True)
out = Path("runs") / f"{record['timestamp'].replace(':', '-')}_{bug}.json"
out.write_text(json.dumps(record, indent=2, ensure_ascii=False))

print(f"Bug            : {bug}")
print(f"Statut         : {record['status']}")
print(f"Outils         : {record['tool_calls']}")
print(f"Erreurs outils : {record['tool_errors']}")
print(f"Confiance      : {record['confidence']}")
print(f"Réparé (pytest): {record['repaired']}")
print(f"Tests touchés  : {record['tests_touched']}")
print(f"Durée          : {duration} s")
print(f"Fiche          : {out}")
