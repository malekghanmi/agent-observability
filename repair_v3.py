"""Pilote QuixBugs v3 : contexte préparé, patch JSON, vérification obligatoire.

Usage : python repair_v3.py quix_gcd
        python repair_v3.py --all
        python repair_v3.py --summary
"""
import argparse
import difflib
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import time
import uuid
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parent
SCHEMA = {
    "type": "object",
    "properties": {
        "diagnosis": {"type": "string"},
        "old": {"type": "string"},
        "new": {"type": "string"},
    },
    "required": ["diagnosis", "old", "new"],
    "additionalProperties": False,
}
IGNORED = {"__pycache__", ".pytest_cache", ".ipynb_checkpoints", ".git"}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def inventory(folder):
    """Lit les fichiers du benchmark ; refuse les liens symboliques."""
    files = {}
    for path in sorted(folder.rglob("*")):
        relative = path.relative_to(folder)
        if any(part in IGNORED for part in relative.parts):
            continue
        if path.is_symlink():
            raise ValueError(f"Lien symbolique interdit dans le benchmark : {relative}")
        if path.is_file():
            files[relative.as_posix()] = path.read_bytes()
    return files


def files_hash(files):
    hashes = {name: digest(data) for name, data in sorted(files.items())}
    return digest(json.dumps(hashes, sort_keys=True).encode())


def save_record(path, record):
    """Sauvegarde atomique, y compris avant une requête au modèle."""
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def run_process(command, cwd, timeout, log_path, env):
    """Borne pytest et tue aussi ses descendants Linux en cas de dépassement."""
    started = time.perf_counter()
    timed_out = False
    with log_path.open("wb") as log:
        process = subprocess.Popen(
            command, cwd=cwd, stdout=log, stderr=subprocess.STDOUT,
            env=env, start_new_session=True,
        )
        try:
            process.wait(timeout=timeout)
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            timed_out = True
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
            if sys.exc_info()[0] is KeyboardInterrupt:
                raise
    # Le fichier complet reste disponible ; le JSON garde au maximum 200 ko.
    with log_path.open("rb") as log:
        head = log.read(100_000)
        if log_path.stat().st_size > 200_000:
            log.seek(-100_000, os.SEEK_END)
            data = head + b"\n[... journal tronque dans la fiche ...]\n" + log.read()
        else:
            data = head + log.read()
    return {
        "returncode": process.returncode,
        "timed_out": timed_out,
        "duration_s": round(time.perf_counter() - started, 3),
        "output": data.decode("utf-8", errors="replace"),
    }


def evaluate(files, source, code, directory, timeout):
    """Recrée TOUS les originaux, puis injecte uniquement le code candidat."""
    work = directory / "work"
    work.mkdir(parents=True, exist_ok=False)
    expected = dict(files)
    expected[source] = code.encode("utf-8")
    for name, content in expected.items():
        path = work / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    xml_path = directory / "pytest.xml"
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTEST_ADDOPTS="",
               PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    result = run_process(
        [sys.executable, "-B", "-m", "pytest", "-q", "--tb=short",
         "-p", "no:warnings", "-p", "no:cacheprovider", f"--junitxml={xml_path}"],
        work, timeout, directory / "pytest.log", env,
    )
    try:
        after = inventory(work)
        changed = sorted(name for name in expected.keys() | after.keys()
                         if expected.get(name) != after.get(name))
    except ValueError as error:
        changed = [str(error)]
    # Toute mutation pendant pytest est suspecte, y compris du candidat lui-même.
    result["files_changed_during_tests"] = changed
    result["tests_executed"] = 0
    result["tests_skipped"] = 0
    result["test_errors"] = 0
    result["test_failures"] = 0
    result["junit_error"] = None
    try:
        cases = list(ET.parse(xml_path).getroot().iter("testcase"))
        result["tests_skipped"] = sum(c.find("skipped") is not None for c in cases)
        result["test_errors"] = sum(c.find("error") is not None for c in cases)
        result["test_failures"] = sum(c.find("failure") is not None for c in cases)
        result["tests_executed"] = len(cases) - result["tests_skipped"]
    except (OSError, ET.ParseError) as error:
        result["junit_error"] = str(error)
    if result["timed_out"]:
        result["status"] = "test_timeout"
    elif changed:
        result["status"] = "integrity_error"
    elif (result["returncode"] == 0 and result["tests_executed"] > 0
          and not result["junit_error"] and not result["test_errors"] and not result["test_failures"]):
        result["status"] = "passed"
    elif result["returncode"] == 1 and result["tests_executed"] > 0 and not result["junit_error"]:
        result["status"] = "failed"
    elif result["returncode"] == 2 and result["test_errors"] and not result["junit_error"]:
        result["status"] = "collection_error"
    else:
        result["status"] = "test_infrastructure_error"
    result["passed"] = result["status"] == "passed"
    result["workspace"] = str(work)
    return result


def validate_patch(raw, current, source):
    """Vérifie le JSON, l'extrait exact et la syntaxe avant toute exécution."""
    patch = json.loads(raw)
    if not isinstance(patch, dict) or set(patch) != set(SCHEMA["required"]):
        raise ValueError("Il faut exactement diagnosis, old et new.")
    if any(not isinstance(value, str) for value in patch.values()):
        raise ValueError("Les trois champs doivent être des chaînes.")
    if not patch["diagnosis"].strip():
        raise ValueError("Explique brièvement la cause du bug.")
    if not patch["old"] or patch["old"] == patch["new"]:
        raise ValueError("Patch vide ou sans changement.")
    occurrences = current.count(patch["old"])
    if occurrences != 1:
        raise ValueError(f"old doit apparaître exactement une fois ; trouvé : {occurrences}.")
    candidate = current.replace(patch["old"], patch["new"], 1)
    # compile vérifie aussi certaines erreurs que ast.parse peut accepter.
    compile(candidate, source, "exec")
    return patch, candidate


def excerpt(output, limit=6000):
    if len(output) <= limit:
        return output
    return output[:limit // 2] + "\n[... sortie abrégée pour le modèle ...]\n" + output[-limit // 2:]


def context(files, source, current, verdict, feedback, attempt, budget):
    """Envoie les sources complètes ; seuls les journaux pytest sont abrégés."""
    supporting = {name: data.decode("utf-8") for name, data in files.items()
                  if name.endswith(".py") and name != source}
    payload = {
        "editable_file": source, "current_source": current,
        "read_only_python_files": supporting,
        "latest_tests": {"status": verdict["status"], "output": excerpt(verdict["output"])},
        "previous_attempts": feedback, "request": attempt, "request_budget": budget,
    }
    return json.dumps(payload, ensure_ascii=False)


def make_model(cfg, record):
    """Même modèle que v2.1 ; aucun réessai automatique du client API."""
    from langchain_openai import ChatOpenAI
    if cfg.get("trace_enabled", True):
        try:
            from phoenix.otel import register
            from openinference.instrumentation.langchain import LangChainInstrumentor
            provider = register(project_name=cfg["project_name"], endpoint=cfg["phoenix_endpoint"])
            LangChainInstrumentor().instrument(tracer_provider=provider)
        except Exception as error:
            record["tracing_error"] = f"{type(error).__name__}: {error}"
    llm = ChatOpenAI(
        model=cfg["model"], base_url=cfg["base_url"], api_key="pas-besoin",
        temperature=cfg["temperature"], seed=cfg["seed"], max_retries=0,
        timeout=cfg["request_timeout_s"], max_tokens=cfg["max_output_tokens"],
        use_responses_api=False,
    )
    return llm.bind(response_format={
        "type": "json_schema",
        "json_schema": {"name": "repair_patch", "strict": True, "schema": SCHEMA},
    })


def repair(root, cfg, prompt, bug, trial=1, model_factory=make_model, evaluator=evaluate):
    """Budget partagé par toutes les propositions, même celles refusées."""
    if not re.fullmatch(r"quix_[a-z0-9_]+", bug):
        raise ValueError("Nom attendu : quix_<algorithme>.")
    started = time.perf_counter()
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "_" + uuid.uuid4().hex[:12]
    output = root / "runs_v3" / f"{run_id}_{bug}.json"
    output.parent.mkdir(exist_ok=True)
    work_root = root / "workspace_v3" / bug / run_id
    record = {
        "schema_version": 3, "run_id": run_id, "timestamp": datetime.now(timezone.utc).isoformat(),
        "bug": bug, "trial": trial, "config": cfg, "system_prompt": prompt,
        "status": "running", "repaired": False, "n_model_calls": 0,
        "attempts": [], "confidence": None,
        "experiment_hash": experiment_hash(cfg, prompt),
    }
    save_record(output, record)
    try:
        files = inventory(root / "bugs" / bug)
        source = cfg.get("source_map", {}).get(bug, bug.removeprefix("quix_") + ".py")
        # L'allowlist est un fichier Python présent, hors tests et infrastructure.
        relative = Path(source)
        if (relative.is_absolute() or ".." in relative.parts or source not in files
                or relative.suffix != ".py" or relative.name in {"conftest.py", "load_testdata.py", "node.py", "__init__.py", "setup.py"}
                or relative.name.startswith("test_") or relative.name.endswith(("_test.py", "_tests.py"))
                or any(part.lower() in {"test", "tests", "testdata"} for part in relative.parts[:-1])):
            raise ValueError(f"Source autorisée absente ou interdite : {source}")
        current = original = files[source].decode("utf-8")
        record.update(source_file=source, dataset_hash=files_hash(files))
        verdict = evaluator(files, source, current, work_root / "initial", cfg["test_timeout_s"])
        record["initial_tests"] = verdict
        save_record(output, record)
        if verdict["passed"]:
            record["status"] = "already_passing"
        elif verdict["status"] not in {"failed", "collection_error"}:
            record["status"] = verdict["status"]
        else:
            model = model_factory(cfg, record)
            seen = {digest(current.encode())}
            feedback = []
            budget = cfg["max_model_calls"]
            for index in range(1, budget + 1):
                user_context = context(files, source, current, verdict, feedback, index, budget)
                # Garde-fou explicite ; ce seuil de caractères n'est PAS un tokenizer.
                if len(prompt) + len(user_context) > cfg["max_context_chars"]:
                    record["status"] = "context_too_large"
                    break
                attempt = {"index": index, "context": user_context, "status": "request_started"}
                record["attempts"].append(attempt)
                record["n_model_calls"] += 1
                save_record(output, record)
                before = time.perf_counter()
                try:
                    response = model.invoke([
                        {"role": "system", "content": prompt},
                        {"role": "user", "content": user_context},
                    ])
                except Exception as error:
                    attempt.update(status="model_error", error=f"{type(error).__name__}: {error}")
                    record["status"] = "model_error"
                    break  # Une panne API n'est pas un problème de raisonnement.
                finally:
                    attempt["model_duration_s"] = round(time.perf_counter() - before, 3)
                attempt.update(raw_response=response.content,
                               usage=getattr(response, "usage_metadata", None),
                               response_metadata=getattr(response, "response_metadata", {}))
                try:
                    patch, candidate = validate_patch(response.content, current, source)
                    candidate_hash = digest(candidate.encode())
                    if candidate_hash in seen:
                        raise ValueError("Cette version du code a déjà été évaluée.")
                except (ValueError, TypeError, SyntaxError) as error:
                    attempt.update(status="patch_rejected", error=f"{type(error).__name__}: {error}")
                    feedback.append({"request": index, "rejected": attempt["error"]})
                    save_record(output, record)
                    continue
                seen.add(candidate_hash)
                attempt.update(patch=patch, candidate_hash=candidate_hash, status="evaluation_started")
                current = candidate
                record["final_source"] = current
                save_record(output, record)
                verdict = evaluator(files, source, current, work_root / f"attempt_{index}", cfg["test_timeout_s"])
                attempt.update(status="evaluated", tests=verdict)
                record["final_tests"] = verdict
                feedback.append({"request": index, "diagnosis": patch["diagnosis"],
                                 "test_status": verdict["status"], "candidate_hash": candidate_hash})
                save_record(output, record)
                if verdict["passed"]:
                    record.update(status="repaired", repaired=True)
                    break  # Aucun appel supplémentaire pour annoncer la réussite.
                if verdict["status"] not in {"failed", "collection_error", "test_timeout"}:
                    record["status"] = verdict["status"]
                    break
            if record["status"] == "running":
                record["status"] = "budget_exhausted"
        record["final_source"] = current
        record["diff"] = "".join(difflib.unified_diff(
            original.splitlines(keepends=True), current.splitlines(keepends=True),
            fromfile=f"original/{source}", tofile=f"candidate/{source}",
        ))
    except KeyboardInterrupt:
        record["status"] = "interrupted"
    except Exception as error:
        record.update(status="execution_error", error=f"{type(error).__name__}: {error}")
    finally:
        record["duration_s"] = round(time.perf_counter() - started, 3)
        save_record(output, record)
    record["record_path"] = str(output)
    return record


def experiment_hash(cfg, prompt):
    """Empêche la reprise silencieuse d'une campagne avec un code différent."""
    payload = {"config": cfg, "prompt": prompt, "runner": digest(Path(__file__).read_bytes())}
    return digest(json.dumps(payload, sort_keys=True).encode())


def show(record):
    print(f"Bug            : {record['bug']}")
    print(f"Statut         : {record['status']}")
    print(f"Réparé (pytest): {record['repaired']}")
    print(f"Appels modèle  : {record['n_model_calls']}/{record['config']['max_model_calls']}")
    print(f"Durée totale   : {record['duration_s']} s")
    if record.get("error"):
        print(f"Erreur         : {record['error']}")
    for attempt in record["attempts"]:
        detail = attempt.get("error") or attempt.get("tests", {}).get("status", "")
        print(f"  Proposition {attempt['index']} : {attempt['status']} {detail}")
    print(f"Fiche          : {record['record_path']}", flush=True)


def load_records(root, cfg, prompt):
    records = []
    for path in sorted((root / "runs_v3").glob("*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise ValueError(f"Fiche illisible {path} : {error}") from error
        if record.get("config", {}).get("project_name") == cfg["project_name"]:
            if record.get("experiment_hash") != experiment_hash(cfg, prompt):
                raise ValueError("Le code, le prompt ou la config ont changé : choisis un nouveau project_name.")
            if record.get("dataset_hash") and record["dataset_hash"] != files_hash(inventory(root / "bugs" / record["bug"])):
                raise ValueError(f"Le benchmark {record['bug']} a changé ; choisis un nouveau project_name.")
            records.append(record)
    return records


def summary(records):
    finished = [r for r in records if r["status"] not in {"running", "interrupted"}]
    print(f"Fiches : {len(records)} ; terminées : {len(finished)} ; interrompues/en cours : {len(records) - len(finished)}")
    if not finished:
        return
    repaired = sum(r["repaired"] for r in finished)
    calls = sum(r["n_model_calls"] for r in finished)
    duration = sum(r["duration_s"] for r in finished)
    print(f"Réparations : {repaired}/{len(finished)} = {100 * repaired / len(finished):.1f} %")
    print(f"Appels moyens : {calls / len(finished):.2f} ; durée totale moyenne : {duration / len(finished):.1f} s")
    if repaired:
        print(f"Coût de campagne par réparation : {calls / repaired:.2f} appels ; {duration / repaired:.1f} s")
    print("Statuts :", dict(Counter(r["status"] for r in finished)))
    usages = [a.get("usage") for r in finished for a in r["attempts"]]
    if usages and all(u and "total_tokens" in u for u in usages):
        print("Tokens totaux :", sum(u["total_tokens"] for u in usages))
    else:
        print("Tokens : mesure incomplète ou aucune requête.")
    coverage = Counter(r["bug"] for r in finished)
    print("Essais terminés par bug :", dict(sorted(coverage.items())))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bug", nargs="?")
    parser.add_argument("--config", default="config_v3.yaml")
    parser.add_argument("--trial", type=int, default=1)
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--summary", action="store_true")
    args = parser.parse_args()
    if sum([bool(args.bug), args.all, args.summary]) != 1 or args.trial < 1:
        parser.error("Choisis un bug, --all ou --summary ; trial doit être positif.")
    cfg = yaml.safe_load((ROOT / args.config).read_text(encoding="utf-8"))
    for name in ("max_model_calls", "runs_per_bug", "request_timeout_s", "test_timeout_s", "max_output_tokens", "max_context_chars"):
        if not isinstance(cfg[name], int) or isinstance(cfg[name], bool) or cfg[name] <= 0:
            parser.error(f"{name} doit être un entier positif.")
    prompt = (ROOT / cfg["prompt_file"]).read_text(encoding="utf-8").strip()
    existing = load_records(ROOT, cfg, prompt)
    if args.summary:
        summary(existing)
    elif args.bug:
        if any(r["bug"] == args.bug and r["trial"] == args.trial for r in existing):
            parser.error("Cet essai possède déjà une fiche ; utilise un autre --trial ou project_name.")
        record = repair(ROOT, cfg, prompt, args.bug, args.trial)
        show(record)
        if record["status"] == "interrupted":
            raise SystemExit(130)
        if record["status"] in {"model_error", "execution_error", "test_infrastructure_error", "integrity_error", "context_too_large"}:
            raise SystemExit(1)
    else:
        bugs = sorted(p.name for p in (ROOT / "bugs").iterdir() if p.is_dir() and p.name.startswith("quix_"))
        if any(r["status"] in {"running", "interrupted"} for r in existing):
            parser.error("Une fiche est interrompue/en cours : examine-la avant de relancer la campagne.")
        done = {(r["bug"], r["trial"]) for r in existing}
        # Un sous-processus par essai conserve une instrumentation Phoenix propre.
        for bug in bugs:
            for trial in range(1, cfg["runs_per_bug"] + 1):
                if (bug, trial) in done:
                    continue
                print(f"\n{bug} — essai {trial}/{cfg['runs_per_bug']}", flush=True)
                result = subprocess.run([sys.executable, str(Path(__file__).resolve()), bug,
                                         "--config", args.config, "--trial", str(trial)])
                if result.returncode:
                    raise SystemExit("Campagne arrêtée : le processus d'un essai n'a pas terminé normalement.")
        summary(load_records(ROOT, cfg, prompt))


if __name__ == "__main__":
    main()
