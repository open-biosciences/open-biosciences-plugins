#!/usr/bin/env python3
"""Check the tool calls written in a plugin's markdown against the servers' declared arguments.

Usage: check_tool_calls.py <plugin dir> --contracts <dir with tool-surface-baseline-*.json>
Exit 0 = every readable call matches, 1 = problems (listed), 2 = cannot run (bad arguments,
unreadable contracts, or no calls found). Static checks only; no network.

The contracts are committed in open-biosciences/biosciences-mcp under
specs/015-fastmcp-4-upgrade/contracts/, and CI reads them from that repository's main
branch. Its own contract test keeps the biosciences-mcp file current, though main can be
ahead of the deployed server. The biosciences-mcp-edge file is a snapshot of another
repository that nothing compares, so refresh it there when an edge tool changes.

A call is a tool name followed closely by its arguments, as a JSON object or as name=value
pairs, with or without the server name in front:
    Call `server:tool` with: {"arg": "value"}
    server:tool(arg="value")
Each needs a tool the server has, only argument names it declares, every required
argument, values of the declared JSON type, and IDs in the format the server accepts.

Limits:
- A call to a server or tool name that is not in the contracts is printed as NOT CHECKED.
  It does not fail the run, so read those lines.
- Only the ID formats in FORMATS are checked, not other values such as a disease_id.
- Citation shorthand without argument names, such as hgnc_get_gene(HGNC:11998), is only
  counted.
- Arguments described in prose, or more than 40 characters after the tool name, are not
  seen.
"""
import ast, json, pathlib, re, sys

CONTRACTS = {
    "biosciences-mcp": "tool-surface-baseline-core.json",
    "biosciences-mcp-edge": "tool-surface-baseline-edge.json",
}
TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool,
         "array": list, "object": dict, "null": type(None)}
FULL_NAME = re.compile(r"\bmcp__(?:plugin_bio-research_)?(biosciences-mcp(?:-edge)?)__")
NAME = re.compile(r"(?<![\w:./-])(?:([A-Za-z][\w-]*):)?([A-Za-z]\w*)\b(?!\*)")
JSON_ARGS = re.compile(r"""[^{}()\[\]]{0,40}?(?=\{\s*["}])""")
WITH = re.compile(r"`?\s+with:\s*`?")
PAREN_ARGS = re.compile(r"(?=\()|\s(?=\(\w+\s*=)")
PLACEHOLDER = object()
# ID formats the biosciences-mcp clients accept, by argument name. The contracts state them
# only in prose, so add_formats() stops the run if a tool's own text no longer shows one.
FORMATS = {
    "chembl_id": r"CHEMBL:\d+",
    "chembl_ids": r"CHEMBL:\d+",
    "ensembl_id": r"ENSG\d{11}",
    "target_id": r"ENSG\d{11}",
    "transcript_id": r"ENST\d{11}",
    "entrez_id": r"NCBIGene:\d+",
    "hgnc_id": r"HGNC:\d+",
    "iuphar_id": r"IUPHAR:\d+",
    "nct_id": r"NCT:\d{8}",
    "pathway_id": r"WP:WP\d+",
    "pubchem_id": r"PubChem:CID\d+",
    "string_id": r"STRING:\d+\.ENSP\d+",
    "uniprot_id": r"UniProtKB:[A-Z][A-Z0-9]{5,9}",
}


def die(msg):
    print(msg, file=sys.stderr)
    print(next(l for l in __doc__.splitlines() if l.startswith("Usage:")), file=sys.stderr)
    sys.exit(2)


def load_contracts(directory):
    """{server: {tool: params}}"""
    servers = {}
    for server, filename in CONTRACTS.items():
        path = directory / filename
        try:
            tools = json.loads(path.read_text(encoding="utf-8"))["tools"]
            servers[server] = {name: tool["params"] for name, tool in tools.items()}
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            die(f"cannot read the tool contract {path}: {e!r}")
        if not servers[server]:
            die(f"the tool contract {path} lists no tools")
        if server == "biosciences-mcp":  # the edge tools take other formats
            add_formats(tools, path)
    return servers


def add_formats(tools, path):
    for name, pattern in FORMATS.items():
        users = [(tool_name, tool) for tool_name, tool in tools.items() if name in tool["params"]]
        if not users:
            die(f"{path}: no tool takes {name} any more; update FORMATS")
        for tool_name, tool in users:
            text = f"{tool.get('description')} {tool['params'][name].get('description')}"
            # target_id is described only as an "Ensembl gene ID CURIE", with no example
            if name != "target_id" and not re.search(pattern, text):
                die(f"{path}: {tool_name} no longer shows the format {pattern} for {name}; update FORMATS")
            tool["params"][name]["format"] = pattern


def read_parens(text, start):
    """Arguments of a tool(...) call: a dict, None for shorthand without names, or ValueError."""
    for close in re.finditer(r"\)", text[start:start + 1000]):
        source = text[start:start + close.end()]
        try:
            call = ast.parse("f" + source, mode="eval").body
        except (SyntaxError, ValueError):
            continue
        if not isinstance(call, ast.Call) or not call.keywords:
            return None
        if call.args or any(k.arg is None for k in call.keywords):
            raise ValueError("mixes named and unnamed arguments")
        return {k.arg: literal(k.value) for k in call.keywords}
    first = text[start:].split(")", 1)[0]
    if re.search(r"\w\s*=", first):
        raise ValueError("arguments could not be read")
    return None


def literal(node):
    if isinstance(node, ast.Name) and node.id in ("true", "false"):
        return node.id == "true"
    try:
        value = ast.literal_eval(node)
    except ValueError:
        return PLACEHOLDER  # e.g. entrez_id=N
    return PLACEHOLDER if value is ... else value


def compare(args, params):
    """Problems between one call's arguments and the tool's declared parameters."""
    problems = [f"unknown argument '{a}' (accepts: {', '.join(params)})" for a in args if a not in params]
    problems += [f"missing required argument '{p}'" for p, spec in params.items()
                 if spec["required"] and p not in args]
    for name, value in args.items():
        declared = params.get(name, {}).get("type")
        if value is PLACEHOLDER or not declared:
            continue
        allowed = [declared] if isinstance(declared, str) else declared
        if not any(isinstance(value, TYPES[t]) and (t == "boolean" or not isinstance(value, bool))
                   for t in allowed):
            problems.append(f"argument '{name}' must be {' or '.join(allowed)}, not {value!r}")
            continue
        pattern = params[name].get("format")
        for item in value if isinstance(value, list) else [value]:
            if pattern and not re.fullmatch(pattern, str(item)):
                problems.append(f"argument '{name}' must look like {pattern}, not {item!r}")
    return problems


def check_text(text, servers):
    """(checked, shorthand, problems, unverified); the last two are [(line, tool, message)]."""
    checked = shorthand = 0
    problems, unverified = [], []
    known = {tool: params for tools in servers.values() for tool, params in tools.items()}
    families = {tool.split("_")[0] + "_" for tool in servers["biosciences-mcp"]}
    text = FULL_NAME.sub(r"\1:", text)
    for m in NAME.finditer(text):
        server, tool = m.groups()
        line = text.count("\n", 0, m.start()) + 1
        label = f"{server}:{tool}" if server else tool
        if server in servers and tool not in servers[server]:
            problems.append((line, label, "no such tool on this server"))
            continue
        params = known.get(tool) if not server else servers.get(server, {}).get(tool)
        json_form = JSON_ARGS.match(text, m.end())
        if json_form and any(n.group(2) in known for n in NAME.finditer(json_form.group())):
            json_form = None  # the object belongs to a later tool name
        if params is None or not json_form:
            json_form = WITH.match(text, m.end()) or None
        paren_form = PAREN_ARGS.match(text, m.end())
        if not (json_form or paren_form):
            continue
        if params is None and not server and not json_form and not (
                tool.startswith(tuple(families)) or any(k.endswith("_" + tool) for k in known)):
            continue  # ordinary prose or code, not one of these servers' tools
        try:
            if json_form:
                try:
                    args = json.JSONDecoder().raw_decode(text, json_form.end())[0]
                except ValueError:
                    raise ValueError("arguments could not be read as JSON") from None
                if not isinstance(args, dict):
                    raise ValueError("arguments are not a JSON object")
            else:
                args = read_parens(text, paren_form.end())
        except ValueError as e:
            if params is not None:
                problems.append((line, label, str(e)))
            continue
        if args is None:
            shorthand += params is not None
        elif params is None:
            unverified.append((line, label, "not in the contracts"))
        else:
            checked += 1
            found = compare(args, params)
            if found:
                problems.append((line, label, "; ".join(found)))
    return checked, shorthand, problems, unverified


def main(argv):
    if argv and argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if len(argv) != 3 or argv[1] != "--contracts":
        die("expected a plugin directory and --contracts")
    plugin, contracts = pathlib.Path(argv[0]), pathlib.Path(argv[2])
    if not plugin.is_dir():
        die(f"not a directory: {plugin}")
    servers = load_contracts(contracts)
    checked = shorthand = failed = skipped = 0
    for path in sorted(plugin.rglob("*.md")):
        c, s, problems, unverified = check_text(path.read_text(encoding="utf-8"), servers)
        checked, shorthand = checked + c, shorthand + s
        failed, skipped = failed + len(problems), skipped + len(unverified)
        for line, tool, message in problems:
            print(f"FAIL {path}:{line} {tool}: {message}")
        for line, tool, message in unverified:
            print(f"NOT CHECKED {path}:{line} {tool}: {message}")
    print(f"{checked} calls checked, {failed} rejected, {skipped} not checked, "
          f"{shorthand} shorthand citations without argument names")
    if not checked:
        die("no tool calls found, so nothing was verified")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
