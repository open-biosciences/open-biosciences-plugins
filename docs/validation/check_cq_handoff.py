#!/usr/bin/env python3
"""Check the /ob-cq-run -> /ob-review handoff contract on a persisted .ob-cq/<cq_id>/ directory.

Usage: check_cq_handoff.py <.ob-cq/cq_id dir> [--skills <bio-research/skills dir>]
Exit 0 = contract satisfied, 1 = violations (listed). Static checks only; no network.
"""
import json, re, sys, pathlib

def main():
    args = sys.argv[1:]
    d = pathlib.Path(args[0])
    skills = pathlib.Path(args[args.index("--skills") + 1]) if "--skills" in args else None
    bad, ok = [], []
    def chk(cond, msg):
        (ok if cond else bad).append(msg)

    r = json.load(open(d / "results.json"))
    nodes, edges = r.get("nodes", []), r.get("edges", [])
    log = r.get("execution_log", [])
    ids = {n["id"] for n in nodes}

    chk(bool(nodes) and bool(edges), "results.json has nodes and edges")
    chk(bool(log), "results.json has a non-empty execution_log")
    for n in nodes:
        chk(bool(n.get("provenance")), f"node {n['id']} has non-empty provenance")
        if n.get("type") == "biolink:Gene":
            p = n.get("properties", {})
            miss = [k for k in ("symbol", "name", "ensembl", "uniprot", "location") if not p.get(k)]
            chk(not miss, f"gene node {n['id']} has the 5 required fields" + (f" (missing {miss})" if miss else ""))
    for e in edges:
        chk(e["source"] in ids and e["target"] in ids, f"edge {e['source']}->{e['target']} endpoints are nodes")
    steps = [e.get("step") for e in log]
    chk(steps == list(range(1, len(steps) + 1)), "execution_log steps are contiguous from 1")
    for e in log:
        for k in ("step", "phase", "tool", "params", "status", "evidence"):
            chk(k in e and e[k] not in (None, "", [], {}), f"log step {e.get('step')} has {k}")
    # provenance tool names must appear in the log (consistency)
    tools = {e.get("tool") for e in log}
    for n in nodes:
        for pv in n.get("provenance", []):
            t = re.split(r"\(", pv)[0]
            chk(t in tools, f"node {n['id']} provenance tool '{t}' appears in execution_log")
    # per-hop rule: validation.json must map each path hop to log steps
    v = json.load(open(d / "validation.json"))
    hops = v.get("path_hops")
    chk(isinstance(hops, list) and hops, "validation.json has path_hops (hop -> execution_log steps)")
    if isinstance(hops, list):
        valid_steps = set(steps)
        for h in hops:
            es, st = h.get("evidence_steps", []), h.get("status")
            name = f"hop {h.get('from')}->{h.get('to')}"
            chk(st in ("SUPPORTED", "UNVERIFIED", "CONTRADICTED"), f"{name} has a valid status")
            if st == "SUPPORTED":
                chk(bool(es) and set(es) <= valid_steps, f"{name} SUPPORTED cites valid execution_log steps")
            if st == "UNVERIFIED":
                chk(not es, f"{name} UNVERIFIED has no evidence_steps")
        path = r.get("metadata", {}).get("validation_score", {}).get("path")
        all_ok = all(h.get("status") == "SUPPORTED" for h in hops)
        chk(path != "VALIDATED" or all_ok, f"path verdict '{path}' is consistent with hop statuses")
        print("hops:", ", ".join(f"{h.get('from')}->{h.get('to')}={h.get('status')}" for h in hops))
    # reviewer side: the review skill must actually read these fields
    if skills:
        rq = (skills / "biosciences-reporting-quality-review" / "SKILL.md").read_text()
        for tok in ("provenance", "execution_log"):
            chk(tok in rq, f"review skill mentions '{tok}'")
        run = (skills / "biosciences-cq-runner" / "SKILL.md").read_text()
        chk("path_hops" in run, "runner skill documents validation.json path_hops")
    print(f"PASS {len(ok)}  FAIL {len(bad)}")
    for m in bad:
        print("  FAIL:", m)
    sys.exit(1 if bad else 0)

if __name__ == "__main__":
    main()
