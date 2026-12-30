# CQ runner -> reviewer handoff smoke test

The contract checker tests internal consistency only: it never sees the CQ definition, so comparing `path_hops` hop by hop with the CQ's `biolink_edges` stays the reviewer's job. A hop dropped, invented or relabelled, or a whole path dropped with a `0/0` edge score, is consistent on its face.

Purpose: show that what `/ob-cq-run` persists is sufficient for `/ob-review` (Dimensions 1, 3, 4 and the per-hop evidence rule) without needing the report text. One CQ, run once, live. Not a performance or regression suite.

## Inputs
- CQ: `cq1` (Palovarotene mechanism for FOP, 6 steps), loaded from `competency-questions-catalog.md` when the HuggingFace dataset is unavailable (documented fallback).
- Skills under test: `bio-research/skills/biosciences-cq-runner`, `biosciences-reporting`, `biosciences-reporting-quality-review` at the PR head.
- Output directory: a scratch directory, never the repo (`<scratch>/.ob-cq/cq1/`).

## Stages and pass criteria
| # | Stage | Action | Pass when |
|---|-------|--------|-----------|
| 1 | Preflight | `hgnc_search_genes("TP53", slim, page_size 1)` | tool answers |
| 2 | Run | Execute the 6 workflow steps with live MCP tools; write `results.json`, `entities.json`, `edges.json`, `validation.json` per the runner skill | all four files written; each step has a status |
| 3 | Contract check | `python3 docs/validation/check_cq_handoff.py <.ob-cq/cq1> --skills bio-research/skills` | exit 0 (exit 1 lists contract violations; exit 2 means the check could not run, for example a missing or malformed file) |
| 4 | Mutation | Copy the output, delete one node's `provenance`, re-run the check | exit 1 and the missing node is named |
| 5 | Report | Format the graph as a Template 6 report per `biosciences-reporting` (the `/ob-report` step) | report exists |
| 6 | Review | Apply `biosciences-reporting-quality-review` Phases 1-5 using the persisted graph; answer Dimensions 1, 3, 4 | each is decided from `provenance`/`execution_log`, not inferred from the report |

## Verdict
- **PASS**: stages 3, 4 behave as stated and stage 6 needed no information the persisted files lack.
- **FAIL / GAP**: any stage 3 violation, or stage 6 had to guess. List each gap with the field the reviewer needed.

## Limits
Slash commands are not invoked: the skill files are followed directly by one session, so this tests the documented contract and the data, not the harness wiring. Live API results change over time.

## Run log: 2026-12-09, PR head 22eed91 plus the fixes below (cq1, live)

| Stage | Result |
|-------|--------|
| 1 Preflight | PASS (`hgnc_search_genes("TP53")` answered) |
| 2 Run | 8 live tool calls, all returned. CQ definition from the local catalog (`duckdb` and `datasets` not installed, so the HuggingFace load was not exercised) |
| 3 Contract check | First run FAIL 2: `validation.json` had no `path_hops` and the runner skill did not define it. After adding `path_hops` to the runner skill: PASS 79 / FAIL 0 |
| 4 Mutation | Dropping one node's `provenance`: caught and named. Claiming path VALIDATED with an unverified hop: caught |
| 5 Report | Template 6 report written from the graph, citing only RETRIEVE calls |
| 6 Review | Dim 1 PASS (4 primary entities resolved). Dim 3 decided from the graph: LOCATE and RETRIEVE present for drug and both genes, so the report's missing search citations are a presentation gap (PARTIAL), not a protocol failure; disease CURIE came from `opentargets_get_associations`, the documented pattern. Dim 4 N/A: `execution_log` shows no drug or trial discovery tool (Template 6) |

Checker re-run 2026-12-30 (no new live CQ run): the stages above were not repeated, but the contract checker was hardened and re-tested on samples rebuilt from the runner skill plus 60 mutations and attacks, including the two mutations logged at stage 4. A consistent sample gives PASS 108 / FAIL 0; honest shapes that the first version rejected (a CQ with no gold-standard path, a no-argument tool call, a TYPE_MISMATCH hop) now pass, and the dishonest shapes it still accepts are of the kind listed under Limits above: it judges consistency, not truth, so a hop that was mislabelled, invented or dropped reads as consistent. One case worth naming: an edge that contradicts a hop, of a type other than the hop's own, can be filed as UNVERIFIED and leave the path PARTIAL where REFUTED is the honest verdict; the runner is told to record it in `discrepancies`, which no check enforces.

Findings:
1. **Fixed:** the runner skill did not define the hop-to-evidence mapping the reviewer needs. Added `path_hops` (status and `evidence_steps` per hop) to `validation.json`.
2. **Fixed:** the runner examples showed cq1 as VALIDATED with 3/3 edges. Live evidence supports 2 of 3 hops, so the examples now show PARTIAL.
3. **Catalog, not fixed:** cq1's gold-standard hop RARG regulates ACVR1 has no workflow step that returns evidence, so cq1 can never reach VALIDATED as written. Marking the hop literature-derived is the sounder fix: BioGRID's RARG record lists no ACVR1 partner (checked live), and both BioGRID and STRING return undirected association, which would score TYPE_MISMATCH against `biolink:regulates` rather than confirm it.
4. **Catalog, not fixed:** the mechanism tool returns the target only as `CHEMBL2003` with a null name. Mapping it to RARG rests on the mechanism text.
5. **Not tested:** slash-command wiring, the HuggingFace dataset load, and `/ob-publish`.
