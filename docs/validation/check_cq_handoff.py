#!/usr/bin/env python3
"""Check the /ob-cq-run -> /ob-review handoff contract on a persisted .ob-cq/<cq_id>/ directory.

Usage: check_cq_handoff.py <.ob-cq/cq_id dir> [--skills <bio-research/skills dir>]
Exit 0 = contract satisfied, 1 = violations (listed), 2 = cannot run (bad arguments or
unreadable files). Static checks only; no network.
"""
import json, re, sys, pathlib

USAGE = __doc__.strip().splitlines()[2]


def die(msg):
    print(msg, file=sys.stderr)
    print(USAGE, file=sys.stderr)
    sys.exit(2)


def parse_args(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(USAGE)
        sys.exit(0 if argv else 2)
    target, skills, rest = None, None, list(argv)
    while rest:
        a = rest.pop(0)
        if a == "--skills":
            if not rest:
                die("--skills needs a directory")
            skills = pathlib.Path(rest.pop(0))
        elif a.startswith("-"):
            die(f"unknown option: {a}")
        elif target is None:
            target = pathlib.Path(a)
        else:
            die(f"unexpected argument: {a}")
    if target is None:
        die("no .ob-cq/<cq_id> directory given")
    if not target.is_dir():
        die(f"not a directory: {target}")
    if skills is not None and not skills.is_dir():
        die(f"not a directory: {skills}")
    return target, skills


def load(d, name, expect=dict):
    p = d / name
    try:
        v = json.loads(p.read_text())
    except FileNotFoundError:
        die(f"missing {p}")
    except json.JSONDecodeError as e:
        die(f"{p} is not valid JSON: {e}")
    if not isinstance(v, expect):
        die(f"{p} must contain a JSON {'object' if expect is dict else 'array'}")
    return v


def main():
    d, skills = parse_args(sys.argv[1:])
    bad, ok = [], []

    def chk(cond, msg):
        (ok if cond else bad).append(msg)

    r = load(d, "results.json")
    v = load(d, "validation.json")
    nodes = r.get("nodes") if isinstance(r.get("nodes"), list) else []
    edges = r.get("edges") if isinstance(r.get("edges"), list) else []
    log = r.get("execution_log") if isinstance(r.get("execution_log"), list) else []
    chk(isinstance(r.get("nodes"), list) and nodes, "results.json has a non-empty nodes list")
    chk(isinstance(r.get("edges"), list), "results.json has an edges list")
    chk(bool(log), "results.json has a non-empty execution_log")

    ids = {n.get("id") for n in nodes if isinstance(n, dict)}
    for i, n in enumerate(nodes):
        if not isinstance(n, dict):
            bad.append(f"node #{i + 1} is not an object")
            continue
        name = n.get("id") or f"#{i + 1}"
        chk(bool(n.get("id")), f"node {name} has an id")
        prov = n.get("provenance")
        chk(isinstance(prov, list) and all(isinstance(p, str) for p in prov) and bool(prov),
            f"node {name} has a non-empty provenance list of tool calls")
        if n.get("type") in ("biolink:Gene", "Gene"):
            p = n.get("properties") or {}
            miss = [k for k in ("symbol", "name", "ensembl", "uniprot", "location") if not p.get(k)]
            chk(not miss, f"gene node {name} has the 5 required fields" + (f" (missing {miss})" if miss else ""))
    for i, e in enumerate(edges):
        if not isinstance(e, dict) or not e.get("source") or not e.get("target"):
            bad.append(f"edge #{i + 1} has a source and a target")
            continue
        chk(e["source"] in ids and e["target"] in ids,
            f"edge {e['source']}->{e['target']} endpoints are nodes")

    steps = [e.get("step") if isinstance(e, dict) else None for e in log]
    chk(steps == list(range(1, len(steps) + 1)), "execution_log steps are contiguous from 1")
    status_of = {}
    for e in log:
        if not isinstance(e, dict):
            bad.append("every execution_log entry is an object")
            continue
        status_of[e.get("step")] = str(e.get("status", "")).upper()
        for k in ("step", "phase", "tool", "params", "status", "evidence"):
            chk(k in e and e[k] not in (None, "", [], {}),
                f"log step {e.get('step')} has {k}"
                + (" (for a SKIP or WARN step, record the error text or \"No results found\")"
                   if k == "evidence" and str(e.get("status", "")).upper() not in ("PASS", "") else ""))

    # provenance tool names must appear in the log (consistency)
    tools = {e.get("tool") for e in log if isinstance(e, dict)}
    for n in nodes:
        if not isinstance(n, dict):
            continue
        prov = n.get("provenance")
        for pv in prov if isinstance(prov, list) else []:
            if not isinstance(pv, str):
                continue
            t = re.split(r"\(", pv)[0]
            chk(t in tools, f"node {n.get('id')} provenance tool '{t}' appears in execution_log")

    # the two files must tell the same story
    rpath = (r.get("metadata") or {}).get("validation_score") or {}
    vpath = v.get("entity_scores") or {}
    chk(bool(rpath.get("path")), "results.json metadata.validation_score has a path verdict")
    chk(rpath.get("path") == vpath.get("path"),
        f"path verdict agrees across files (results.json {rpath.get('path')!r}, validation.json {vpath.get('path')!r})")
    chk(r.get("validation_status") == v.get("validation_status"),
        f"validation_status agrees across files (results.json {r.get('validation_status')!r}, "
        f"validation.json {v.get('validation_status')!r})")
    for name, key in (("entities.json", "nodes"), ("edges.json", "edges")):
        side = load(d, name, expect=list)
        chk(side == r.get(key), f"{name} matches results.json {key}")

    # per-hop rule: validation.json must map each path hop to log steps
    hops = v.get("path_hops")
    chk(isinstance(hops, list) and bool(hops), "validation.json has path_hops (hop -> execution_log steps)")
    if isinstance(hops, list) and hops:
        valid_steps = {s for s in steps if s is not None}
        passed = {s for s, st in status_of.items() if st == "PASS"}
        statuses = []
        for h in hops:
            if not isinstance(h, dict):
                bad.append("every path_hops entry is an object")
                continue
            es, st = h.get("evidence_steps"), h.get("status")
            statuses.append(st)
            name = f"hop {h.get('from')}->{h.get('to')}"
            chk(bool(h.get("from")) and bool(h.get("to")), f"{name} names both endpoints")
            chk(st in ("SUPPORTED", "UNVERIFIED", "CONTRADICTED"), f"{name} has a valid status")
            if st in ("SUPPORTED", "CONTRADICTED"):
                es = es if isinstance(es, list) else []
                chk(bool(es) and set(es) <= valid_steps, f"{name} {st} cites valid execution_log steps")
                chk(set(es) <= passed, f"{name} {st} cites steps that succeeded")
            if st == "SUPPORTED":
                chk(h.get("from") in ids and h.get("to") in ids, f"{name} SUPPORTED has both endpoints as nodes")
                chk(any(e.get("source") == h.get("from") and e.get("target") == h.get("to")
                        for e in edges if isinstance(e, dict)),
                    f"{name} SUPPORTED is in the discovered edges")
            if st == "UNVERIFIED":
                chk(not es, f"{name} UNVERIFIED has no evidence_steps")
                chk(not any(e.get("source") == h.get("from") and e.get("target") == h.get("to")
                            for e in edges if isinstance(e, dict)),
                    f"{name} UNVERIFIED is absent from the discovered edges")
        # the hop list must cover the whole gold-standard path, not just the supported part
        m = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*", str(rpath.get("edges", "")))
        if m:
            chk(len(hops) == int(m.group(2)),
                f"path_hops covers every gold-standard hop ({len(hops)} listed, edge score claims {m.group(2)})")
            chk(int(m.group(1)) == sum(1 for s in statuses if s == "SUPPORTED"),
                f"edge score numerator {m.group(1)} matches the SUPPORTED hop count "
                f"{sum(1 for s in statuses if s == 'SUPPORTED')}")
        path = rpath.get("path")
        if statuses:
            if all(s == "SUPPORTED" for s in statuses):
                chk(path == "VALIDATED", f"path verdict '{path}' is consistent with hop statuses (all SUPPORTED)")
            elif any(s == "CONTRADICTED" for s in statuses):
                chk(path == "REFUTED", f"path verdict '{path}' is consistent with hop statuses (a hop is CONTRADICTED)")
            elif all(s == "UNVERIFIED" for s in statuses):
                chk(path == "INCONCLUSIVE", f"path verdict '{path}' is consistent with hop statuses (no hop supported)")
            else:
                chk(path == "PARTIAL", f"path verdict '{path}' is consistent with hop statuses (some hops supported)")
            chk(bool(edges) or not any(s == "SUPPORTED" for s in statuses),
                "a graph with a SUPPORTED hop has at least one edge")
        print("hops:", ", ".join(f"{h.get('from')}->{h.get('to')}={h.get('status')}"
                                 for h in hops if isinstance(h, dict)))
    # reviewer side: the review skill must actually read these fields
    if skills:
        try:
            rq = (skills / "biosciences-reporting-quality-review" / "SKILL.md").read_text()
            run = (skills / "biosciences-cq-runner" / "SKILL.md").read_text()
        except OSError as e:
            die(f"cannot read the skills under {skills}: {e}")
        for tok in ("provenance", "execution_log", "path_hops"):
            chk(tok in rq, f"review skill mentions '{tok}'")
        chk("path_hops" in run, "runner skill documents validation.json path_hops")
    print(f"PASS {len(ok)}  FAIL {len(bad)}")
    for m in bad:
        print("  FAIL:", m)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
