"""Bind scientific identifiers and code to evidence in the source PDF."""
import ast
from collections import Counter, defaultdict
import re

from .subscripts import restored_subscript, subscript_bindings

_WORD = r"[A-Za-z][A-Za-z0-9]*"
_PRINTED = re.compile(rf"(?<![A-Za-z0-9_]){_WORD}(?:_{_WORD})+(?![A-Za-z0-9_])")
_TAG = re.compile(r"<b\d+>")
_TAGGED = re.compile(rf"(?<![A-Za-z0-9_]){_WORD}(?:<b\d+>{_WORD})+(?![A-Za-z0-9_])")

# A version suffix alone is common in flattened scientific prose (e.g. Table2).
# Require an internal case boundary as well, plus independent in-text use.
_VERSIONED = re.compile(r"(?<![\w.-])[A-Za-z]{3,}[0-9]+(?![\w-]|\.[A-Za-z0-9])")
_MIXED_CASE = re.compile(r"[a-z][A-Z]|[A-Z]{2}[a-z]")
_NAMED_RESOURCE = re.compile(
    r"\b(?:library|dataset|solver|toolkit|algorithm|framework|package)\s+([A-Za-z]{3,})\b", re.I
)
_NUMBERED_LABEL = re.compile(r"[A-Za-z]\d+(?:\.\d+)*(?: [A-Z][a-z]+){1,2}")
_TITLE_VERSION = re.compile(r"[A-Z][a-zA-Z]+ \d+(?:\.\d+)*")
_SHORT_TITLE = re.compile(r"[A-Z][a-zA-Z]+(?: [A-Z][a-zA-Z]+){0,2}")
_CODE_CAPTION = re.compile(
    r"(?:Python(?: (?:source )?code| (?:code )?(?:example|snippet))?|"
    r"(?:Python )?import statement|code (?:snippet|listing)|library function)[:.]?", re.I
)


def _confirmed_import(line, neighbors):
    # Never execute source content. Grammar alone cannot distinguish e.g. the
    # English phrase "import costs" from a Python statement.
    if len(line) > 256 or not line.startswith(("import ", "from ")):
        return False
    if not re.fullmatch(r"[A-Za-z_0-9.,* ]+", line):
        return False
    try:
        statement, = ast.parse(line).body
    except (SyntaxError, ValueError):
        return False
    if not isinstance(statement, (ast.Import, ast.ImportFrom)):
        return False
    if any(_CODE_CAPTION.fullmatch(other) for other in neighbors):
        return True
    # A nearby use of the actual imported binding also establishes code context.
    for alias in statement.names:
        name = alias.asname or alias.name.split(".")[0]
        if name == "*":
            continue
        use = re.compile(rf"(?<![\w.]){re.escape(name)}(?:\.[A-Za-z_]\w*)*\(")
        if any(use.search(other) for other in neighbors):
            return True
    return False


def _neighbors(text, match):
    left = re.search(r"([A-Za-z]+)\s+$", text[max(match.start()-48, 0):match.start()])
    right = re.match(r"\s+([A-Za-z]+)", text[match.end():match.end()+48])
    return (left[1] if left else "", right[1] if right else "")


class SourceIdentifiers:
    def __init__(self, pages, links=(), subscripts=None):
        pages = tuple(pages)
        from .linked_text import printed_links
        self.links = printed_links(pages, links)
        self.subscripts = subscripts or {}
        self.examples = defaultdict(set)
        self.standalone_literals = set()
        standalone_names, inline_names = set(), set()
        standalone_lines, named_resources, split_names = set(), set(), set()
        numbered_names = set()
        unconfirmed_imports = set()
        for page in pages:
            lines = [line.strip() for line in page.splitlines()]
            for index, line in enumerate(lines):
                if len(line) <= 80:
                    standalone_lines.add(line)
                for match in _NAMED_RESOURCE.finditer(line):
                    if _MIXED_CASE.search(match[1]):
                        named_resources.add(match[1])
                if index and _NUMBERED_LABEL.fullmatch(line):
                    vendor = lines[index-1]
                    name = vendor.removesuffix(":")
                    if name.isascii() and name.isalpha() and _MIXED_CASE.search(name):
                        split_names.add((vendor, line))
                if index:
                    left = lines[index-1]
                    if ((_TITLE_VERSION.fullmatch(left) and _SHORT_TITLE.fullmatch(line))
                            or (_SHORT_TITLE.fullmatch(left) and _TITLE_VERSION.fullmatch(line))):
                        numbered_names.add((left, line))
                if line.startswith(("import ", "from ")):
                    neighbors = lines[max(0, index - 1):index] + lines[index + 1:index + 2]
                    if _confirmed_import(line, neighbors):
                        self.standalone_literals.add(line)
                    else:
                        unconfirmed_imports.add(line)
                for match in _VERSIONED.finditer(line):
                    name = match.group()
                    if not _MIXED_CASE.search(name):
                        continue
                    if name == line:
                        standalone_names.add(name)
                    else:
                        context = line[:match.start()] + " " + line[match.end():]
                        if len(re.findall(r"\b[A-Za-z]{2,}\b", context)) >= 2:
                            inline_names.add(name)
            for match in _PRINTED.finditer(page):
                self.examples[match[0]].add(_neighbors(page, match))

        # A text-only callback cannot distinguish identical imports from separate locations.
        self.standalone_literals.difference_update(unconfirmed_imports)
        self.standalone_literals.update(standalone_names & inline_names)
        self.standalone_literals.update(standalone_lines & named_resources)
        # A chart can wrap a vendor and model on separate baselines. Require
        # the full name printed contiguously elsewhere before protecting either.
        witnessed_models = []
        for vendor, model in split_names:
            name = vendor.removesuffix(":") + " " + model
            witness = re.compile(r"(?<![\w.-])" + re.escape(name) + r"(?![\w-]|\.[A-Za-z0-9])")
            if any(witness.search(page) for page in pages):
                self.standalone_literals.update((vendor, model))
                witnessed_models.append(re.escape(name))
        # A conventional title-case name can also be printed over two lines.
        # Require the full spelling in a list directly beside a confirmed model.
        if witnessed_models:
            peer = "(?:" + "|".join(witnessed_models) + ")"
            join = r"(?:,? (?:and|or) |, )"
            for first, second in numbered_names:
                full = re.escape(first + " " + second)
                pair = re.compile(r"(?<![\w-])(?:" + peer + join + full + "|" + full + join + peer + r")(?![\w-])")
                if any(pair.search(page) for page in pages):
                    self.standalone_literals.update((first, second))

    def bindings(self, source):
        from .linked_text import link_bindings
        names = link_bindings(source, self.links) if "://" in source else {}
        names.update(self._identifier_bindings(source))
        names.update(subscript_bindings(source, self.subscripts))
        return names

    def _identifier_bindings(self, source):
        if source.strip() in self.standalone_literals or source.strip() in self.examples:
            return {source.strip(): source.strip()}
        if not self.examples or "<b" not in source or "⟦" in source or "⟧" in source:
            return {}
        result = {}
        counts = Counter(_TAG.findall(source))
        for match in _TAGGED.finditer(source):
            name = _TAG.sub("_", match[0])
            if name not in self.examples or min(map(len, name.split("_"))) < 2:
                continue
            tags = _TAG.findall(match[0])
            if any(counts[t] != 1 or t.replace("<", "</", 1) in source for t in tags):
                continue
            left, right = _neighbors(source, match)
            if source.strip() != match[0] and not any(
                (left and left == a) or (right and right == b) for a, b in self.examples[name]
            ):
                continue
            # An unmarked duplicate would make a bare returned spelling ambiguous.
            if name in source or name in result:
                result[name] = None
            else:
                result[name] = match[0]
        return {name: tagged for name, tagged in result.items() if tagged}


def encode_identifiers(source, bindings):
    for name, tagged in bindings.items():
        source = source.replace(tagged, f"⟦{name}⟧")
    return source


def restore_identifiers(output, bindings):
    if not bindings or not isinstance(output, str):
        return output
    for name, tagged in bindings.items():
        tagged, output = restored_subscript(name, tagged, output)
        bare = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])")
        marker = f"⟦{name}⟧"
        if marker in output:
            if output.count(marker) != 1:
                return None
            output = output.replace(marker, tagged)
        elif tagged not in output:
            if len(bare.findall(output)) != 1:
                return None
            output = bare.sub(tagged, output, count=1)
        if output.count(tagged) != 1 or (name != tagged and bare.search(output)):
            return None
    return output
