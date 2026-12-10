"""Bind native inline subscript tokens to names witnessed in the printed PDF."""
import re

# A few preceding prose words distinguish the printed occurrence from other uses
# of the same name, including a name followed by an independent math object.
_CONTEXT = re.compile(r"(?<![A-Za-z0-9_-])((?:[A-Za-z]+ ){3})([A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*)$")
_TAGGED = re.compile(r"(?<![A-Za-z0-9_-])([A-Za-z][A-Za-z0-9]*(?:-\s*[A-Za-z0-9]+)*)(<b\d+>)(?=[,.;:)])")
_SCRIPT = re.compile(r"[a-z0-9α-ω]")
_PUNCT = ",.;:)"


def _flat(value):
    return " ".join(re.sub(r"(?<=-)\s+", "", value).split())


def printed_subscripts(textpage):
    evidence = []
    for block in textpage.extractDICT()["blocks"]:
        prefix = ""
        for line in block.get("lines", ()):
            if line["dir"][0] < .99 or abs(line["dir"][1]) > .02:
                prefix = ""
                continue
            spans = line["spans"]
            prefix = (prefix[-120:] + " ") if prefix else ""
            for i, span in enumerate(spans):
                if i and i + 1 < len(spans) and _SCRIPT.fullmatch(span["text"]):
                    base, following = spans[i-1], spans[i+1]["text"][:1]
                    em = base["size"]
                    gap = span["bbox"][0] - base["bbox"][2]
                    drop = span["origin"][1] - base["origin"][1]
                    visible = all(s.get("alpha", 255) and s.get("char_flags", 24) & 24
                                  for s in spans[i-1:i+2])
                    if (visible and following and following in _PUNCT and not base["text"].endswith(" ")
                            and .42 * em <= span["size"] <= .82 * em and .07 * em <= drop <= .38 * em
                            and -.08 * em <= gap <= .14 * em
                            and abs(spans[i+1]["origin"][1] - base["origin"][1]) < .1 * em):
                        m = _CONTEXT.search(_flat(prefix))
                        if m and sum(c.isupper() or c.isdigit() for c in m[2]) >= 2:
                            evidence.append((m[1], m[2], span["text"], following))
                prefix += span["text"]
    return evidence


def unique_subscripts(pages, observations):
    # Reject the same context elsewhere even if that occurrence did not yield a
    # geometric subscript. A text-only translator has no paragraph coordinates.
    if not observations:
        return {}
    printed = "\n".join(_flat(page) for page in pages)
    return {(ctx, name, punct): sub for ctx, name, sub, punct in set(observations)
            if printed.count(ctx + name) == 1}


def subscript_bindings(source, evidence):
    if not evidence or "<b" not in source or "⟦" in source or "⟧" in source:
        return {}
    result = {}
    for match in _TAGGED.finditer(source):
        raw, tag = match.groups()
        name = _flat(raw)
        context = _CONTEXT.search(_flat(source[:match.end(1)]))
        if not context or source.count(tag) != 1 or tag.replace("<", "</", 1) in source:
            continue
        sub = evidence.get((context[1], name, source[match.end()]))
        if sub:
            key = name + "_" + sub
            result[key] = None if key in result or key in source else match[0]
    return {key: tagged for key, tagged in result.items() if tagged}


def restored_subscript(name, tagged, output):
    """Normalize a printed hyphen break and repair an unambiguous old response."""
    match = re.fullmatch(r"([A-Za-z][A-Za-z0-9]*(?:-\s*[A-Za-z0-9]+)*)(<b\d+>)", tagged)
    if not match:
        return tagged, output
    base, tag = _flat(match[1]), match[2]
    if not name.startswith(base + "_") or not _SCRIPT.fullmatch(name[len(base) + 1:]):
        return tagged, output
    if tagged in output and output.count(tag) == 1:
        output = output.replace(tagged, base + tag)
    tagged = base + tag
    if output.count(tag) == 1 and tagged not in output:
        # Do not cross punctuation, a second noun's identifier or another
        # formula. Ambiguous/missing objects go through normal alias validation.
        anchor = rf"(?<![A-Za-z0-9_-]){re.escape(base)}(?![A-Za-z0-9_-])"
        if len(re.findall(anchor, output)) == 1:
            output = re.sub(rf"({anchor})(的[\u3400-\u9fff]{{1,24}}){re.escape(tag)}",
                            lambda m: m[1] + tag + m[2], output)
    return tagged, output
