#!/usr/bin/env python3
"""Check the /ob-cq-run -> /ob-review handoff contract on a persisted .ob-cq/<cq_id>/ directory.

Usage: check_cq_handoff.py <.ob-cq/cq_id dir> [--skills <bio-research/skills dir>]
Exit 0 = contract satisfied, 1 = violations (listed), 2 = cannot run (bad arguments or
unreadable files). Static checks only; no network.

Limit: this checks that the persisted files agree with each other and with the per-hop
evidence rule. It cannot see the CQ definition, so it cannot tell whether path_hops is
the CQ's real gold-standard path: a hop dropped with the edge score lowered to match, a
hop replaced by an invented one, an endpoint relabelled, or every hop dropped with a 0/0
score all read as consistent. Comparing path_hops with the CQ's own biolink_edges, one
hop at a time, stays the reviewer's job.
"""
import json, re, sys, pathlib

USAGE = next((l for l in (__doc__ or "").splitlines() if l.startswith("Usage:")),
             "Usage: check_cq_handoff.py <.ob-cq/cq_id dir> [--skills <skills dir>]")


def die(msg):
    print(msg, file=sys.stderr)
    print(USAGE, file=sys.stderr)
    sys.exit(2)


def parse_args(argv):
    if not argv:
        die("no .ob-cq/<cq_id> directory given")
    if argv[0] in ("-h", "--help"):
        print(USAGE)
        sys.exit(0)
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
    except OSError as e:
        die(f"cannot read {p}: {e}")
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

    ids = {n["id"] for n in nodes if isinstance(n, dict) and isinstance(n.get("id"), str)}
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
        if isinstance(e.get("step"), int):
            status_of[e["step"]] = str(e.get("status", "")).upper()
        for k in ("step", "phase", "tool", "status", "evidence"):
            chk(k in e and e[k] not in (None, "", [], {}),
                f"log step {e.get('step')} has {k}"
                + (" (for a SKIP or WARN step, record the error text or \"No results found\")"
                   if k == "evidence" and e.get("status")
                   and not str(e.get("status", "")).upper().startswith(("PASS", "SUCCESS")) else ""))
        # a no-argument call is legitimate (e.g. clinicaltrials_search_trials()), so params
        # must be present but may be empty
        chk("params" in e and isinstance(e["params"], (dict, list)), f"log step {e.get('step')} has params")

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
    chk(isinstance(hops, list), "validation.json has a path_hops list (hop -> execution_log steps)")
    m = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*(?:\(\s*\d+(?:\.\d+)?\s*%\s*\))?\s*", str(rpath.get("edges", "")))
    chk(m is not None,
        f"metadata.validation_score.edges is an N/M edge score (found {rpath.get('edges')!r})")
    chk(rpath.get("path") in ("VALIDATED", "PARTIAL", "REFUTED", "INCONCLUSIVE"),
        f"path verdict is one of VALIDATED / PARTIAL / REFUTED / INCONCLUSIVE (found {rpath.get('path')!r})")
    if isinstance(hops, list) and not hops:
        # cq3, cq12, cq13 and cq15 define no gold-standard path; an empty list is then honest,
        # but only if the edge score agrees that there was nothing to match
        chk(m is not None and m.group(2) == "0",
            f"path_hops is empty only for a CQ with no gold-standard path (edge score {rpath.get('edges')!r})")
        chk(rpath.get("path") == "INCONCLUSIVE",
            f"with no gold-standard hops the path verdict is INCONCLUSIVE (found {rpath.get('path')!r})")
        print("hops: none declared (no gold-standard path)")
    if isinstance(hops, list) and hops:
        valid_steps = {s for s in steps if isinstance(s, int)}
        passed = {s for s, st in status_of.items()
                  if st.startswith("PASS") or st.startswith("SUCCESS")}
        statuses, seen = [], set()
        for h in hops:
            if not isinstance(h, dict):
                bad.append("every path_hops entry is an object")
                continue
            es, st = h.get("evidence_steps"), h.get("status")
            statuses.append(st)
            name = f"hop {h.get('from')}->{h.get('to')}"
            chk(bool(h.get("from")) and bool(h.get("to")), f"{name} names both endpoints")
            key = (str(h.get("from")), str(h.get("to")), str(h.get("type")))
            chk(key not in seen, f"{name} ({h.get('type')}) appears once in path_hops")
            seen.add(key)
            chk(st in ("SUPPORTED", "UNVERIFIED", "CONTRADICTED"), f"{name} has a valid status")
            if st in ("SUPPORTED", "CONTRADICTED"):
                es = [s for s in es if isinstance(s, int)] if isinstance(es, list) else []
                chk(bool(es) and set(es) <= valid_steps, f"{name} {st} cites valid execution_log steps")
                chk(set(es) <= passed, f"{name} {st} cites steps that succeeded "
                    f"(cited {es}, statuses {[status_of.get(s) for s in es]})")
            if st == "SUPPORTED":
                chk(h.get("from") in ids and h.get("to") in ids, f"{name} SUPPORTED has both endpoints as nodes")
                match = [e for e in edges if isinstance(e, dict)
                         and e.get("source") == h.get("from") and e.get("target") == h.get("to")]
                chk(bool(match), f"{name} SUPPORTED is in the discovered edges")
                chk(not match or not h.get("type") or any(e.get("type") == h.get("type") for e in match),
                    f"{name} SUPPORTED matches the edge type {h.get('type')!r} "
                    f"(graph has {[e.get('type') for e in match]})")
            if st == "UNVERIFIED":
                # it may cite the steps that were tried and returned nothing useful, but
                # those steps must exist
                es = [s for s in es if isinstance(s, int)] if isinstance(es, list) else []
                chk(set(es) <= valid_steps, f"{name} UNVERIFIED cites valid execution_log steps")
                # an edge of the hop's own type would make it supported; an edge of another
                # type is a TYPE_MISMATCH and leaves the hop unverified
                chk(not any(e.get("source") == h.get("from") and e.get("target") == h.get("to")
                            and (not h.get("type") or e.get("type") == h.get("type"))
                            for e in edges if isinstance(e, dict)),
                    f"{name} UNVERIFIED has no matching edge of its own type in the graph")
        # the hop list must cover the whole gold-standard path, not just the supported part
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
