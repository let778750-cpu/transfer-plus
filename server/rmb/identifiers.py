"""Bind a PDF identifier split by native formula markers to its original spelling."""
from collections import Counter, defaultdict
import re

_WORD = r"[A-Za-z][A-Za-z0-9]*"
_PRINTED = re.compile(rf"(?<![A-Za-z0-9_]){_WORD}(?:_{_WORD})+(?![A-Za-z0-9_])")
_TAG = re.compile(r"<b\d+>")
_TAGGED = re.compile(rf"(?<![A-Za-z0-9_]){_WORD}(?:<b\d+>{_WORD})+(?![A-Za-z0-9_])")


def _neighbors(text, match):
    left = re.search(r"([A-Za-z]+)\s+$", text[max(match.start()-48, 0):match.start()])
    right = re.match(r"\s+([A-Za-z]+)", text[match.end():match.end()+48])
    return (left[1] if left else "", right[1] if right else "")


class SourceIdentifiers:
    def __init__(self, pages):
        self.examples = defaultdict(set)
        for page in pages:
            for match in _PRINTED.finditer(page):
                self.examples[match[0]].add(_neighbors(page, match))

    def bindings(self, source):
        if source.strip() in self.examples:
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
