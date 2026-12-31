"""Self-test for check_tool_calls.py: python3 -m unittest discover -s docs/validation"""
import contextlib
import io
import unittest
import unittest.mock

from check_tool_calls import FORMATS, add_formats, check_text


def param(kind, required=False):
    return {"type": kind, "required": required}


SERVERS = {
    "biosciences-mcp": {
        "x_get_gene": {"gene_id": param("string", True), "slim": param("boolean"),
                       "limit": param("integer"), "cursor": param(["string", "null"])},
        "x_get_protein": {"uniprot_id": {**param("string", True), "format": r"UniProtKB:\w+"}},
        "x_get_batch": {"ids": {**param("array", True), "format": r"CHEMBL:\d+"}},
    },
    "biosciences-mcp-edge": {"get_screens": {"entrez_id": param("integer", True), "hit_only": param("boolean")}},
}


class CheckText(unittest.TestCase):
    def run_check(self, text):
        checked, shorthand, problems, unverified = check_text(text, SERVERS)
        return checked, shorthand, [p[2] for p in problems], [u[1] for u in unverified]

    def assert_ok(self, text):
        self.assertEqual(self.run_check(text), (1, 0, [], []))

    def assert_fails(self, text, message):
        problems = self.run_check(text)[2]
        self.assertEqual(len(problems), 1, problems)
        self.assertIn(message, problems[0])

    def test_every_call_style_is_read(self):
        for text in ('Call `biosciences-mcp:x_get_gene` with: {"gene_id": "A", "cursor": null}',
                     'Call biosciences-mcp:x_get_gene with: {"gene_id": "A"}',
                     'Call `biosciences-mcp:x_get_gene` with `{"gene_id": "A"}`.',
                     'Call `biosciences-mcp:x_get_gene` with:\n{\n  "gene_id": "A",\n  "slim": true\n}',
                     'Call `x_get_gene` with: {"gene_id": "A"}',
                     'biosciences-mcp-edge:get_screens(entrez_id=7, hit_only=true)',
                     '| `biosciences-mcp-edge:get_screens(entrez_id=N, hit_only=false)` |',
                     'x_get_gene(gene_id="A (b)")',
                     'Call `biosciences-mcp:x_get_gene` with arguments: {"gene_id": "A"}',
                     'Call **`biosciences-mcp:x_get_gene`** with: {"gene_id": "A"}',
                     'Call `biosciences-mcp:x_get_gene` with\n```json\n{"gene_id": "A"}\n```',
                     '"tool": "x_get_gene",\n"params": {"gene_id": "A"}',
                     'mcp__plugin_bio-research_biosciences-mcp__x_get_gene (gene_id="A")',
                     'biosciences-mcp:x_get_gene(gene_id=...)'):
            with self.subTest(text):
                self.assert_ok(text)

    def test_rejected_arguments_fail_in_every_style(self):
        for text in ('Call `biosciences-mcp:x_get_gene` with: {"gene_id": "A", "species": 9606}',
                     'Call `x_get_gene` with `{"gene_id": "A", "species": 9606}`',
                     'biosciences-mcp:x_get_gene(gene_id="A", species=9606)',
                     'x_get_gene(gene_id="A", species=9606)',
                     'Call **`biosciences-mcp:x_get_gene`** using {"gene_id": "A", "species": 9606}',
                     'mcp__biosciences-mcp__x_get_gene(gene_id="A", species=9606)'):
            with self.subTest(text):
                self.assert_fails(text, "unknown argument 'species'")

    def test_missing_required_argument(self):
        self.assert_fails('Call `biosciences-mcp:x_get_gene` with: {"slim": true}', "missing required argument 'gene_id'")

    def test_wrong_type(self):
        self.assert_fails('Call `biosciences-mcp:x_get_gene` with: {"gene_id": ["A", "B"]}', "'gene_id' must be string")
        self.assert_fails('Call `biosciences-mcp:x_get_gene` with: {"gene_id": "A", "limit": true}', "'limit' must be integer")

    def test_id_format(self):
        self.assert_ok('Call `biosciences-mcp:x_get_protein` with: {"uniprot_id": "UniProtKB:P04637"}')
        self.assert_ok("x_get_protein(uniprot_id=N)")
        self.assert_ok('Call `x_get_batch` with: {"ids": ["CHEMBL:1", "CHEMBL:2"]}')
        self.assert_fails('Call `biosciences-mcp:x_get_protein` with: {"uniprot_id": "P04637"}', "must look like UniProtKB:")
        self.assert_fails('Call `x_get_batch` with: {"ids": ["CHEMBL:1", "CHEMBL2"]}', "not 'CHEMBL2'")

    def test_a_format_a_tool_no_longer_shows_stops_the_run(self):
        shown = {"a": {"description": "e.g. NCT:00000001", "params": {"nct_id": param("string", True)}}}
        with unittest.mock.patch.dict(FORMATS, {"nct_id": r"NCT:\d{8}"}, clear=True):
            add_formats(shown, "contract.json")
            self.assertIn("format", shown["a"]["params"]["nct_id"])
            changed = {"b": {"description": "e.g. NCT00000001", "params": {"nct_id": param("string", True)}}}
            for tools in ({**shown, **changed}, {"c": {"description": "e.g. NCT:00000001", "params": {}}}):
                with self.subTest(tools), self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                    add_formats(tools, "contract.json")

    def test_unknown_tool_fails_even_when_only_named(self):
        self.assert_fails("| step | `biosciences-mcp:x_get_genes` |", "no such tool")

    def test_tool_on_the_other_server_fails(self):
        self.assert_fails("biosciences-mcp:get_screens(entrez_id=7)", "no such tool")

    def test_unreadable_arguments_fail(self):
        self.assert_fails('Call `biosciences-mcp:x_get_gene` with: {"gene_id": A}', "could not be read")
        self.assert_fails('biosciences-mcp:x_get_gene(gene_id="A", ...)', "could not be read")
        self.assert_fails('biosciences-mcp:x_get_gene("A", slim=true)', "unnamed arguments")
        self.assert_fails('biosciences-mcp:x_get_gene(gene_id=A:1)', "could not be read")

    def test_unverifiable_calls_are_reported_not_passed(self):
        self.assertEqual(self.run_check('Call `other-mcp:find` with: {"q": 1}'), (0, 0, [], ["other-mcp:find"]))
        self.assertEqual(self.run_check('get_gene(gene_id="A")'), (0, 0, [], ["get_gene"]))
        self.assertEqual(self.run_check('x_get_genes(gene_id="A")'), (0, 0, [], ["x_get_genes"]))

    def test_arguments_belong_to_the_nearest_tool(self):
        self.assert_ok('x_get_gene then `get_screens` with: {"entrez_id": 7}')

    def test_lists_and_wildcards_are_not_calls(self):
        for text in ('"tools": ["x_get_gene"], "counts": {"a": 1}', "the `biosciences-mcp:x_*` tools"):
            with self.subTest(text):
                self.assertEqual(self.run_check(text), (0, 0, [], []))

    def test_citation_shorthand_is_counted(self):
        self.assertEqual(self.run_check("[Source: x_get_gene(HGNC:1)]"), (0, 1, [], []))

    def test_line_number(self):
        self.assertEqual(check_text("a\nb\nbiosciences-mcp:x_get_gene(slim=true)", SERVERS)[2][0][0], 3)


if __name__ == "__main__":
    unittest.main()
