"""Protect a printed hyperlink across native font runs and underscore objects."""
import re

_URL = re.compile(r"https?://[^\s<>\[\]\"“”]+", re.I)
_TAG = re.compile(r"</?b\d+>")


def printed_links(pages, annotations):
    # An annotation can point to a redirect, a different URL or invisible text.
    # Only bind its address when the printed page independently spells it out.
    pages = [text for text in pages if "://" in text]
    joined = ["".join(text.split()) for text in pages]
    confirmed = {url for url in annotations if isinstance(url, str) and _URL.fullmatch(url)
                 and any(url in page for page in joined)}
    raw = {m.group().rstrip(".,;:，。；：)") for page in pages for m in _URL.finditer(page)}
    # An unbroken printed link needs no annotation. When a line ends part way
    # through a confirmed address, choose the complete address.
    return sorted(confirmed | {u for u in raw if not any(v.startswith(u) for v in confirmed)},
                  key=len, reverse=True)


def link_bindings(source, links):
    if not links or "⟦" in source or "⟧" in source:
        return {}
    # A singleton object can represent an underscore in a PDF link. Match its
    # value only when the entire reconstructed address is attested in print.
    tokens = list(re.finditer(r"</?b\d+>|[^\s]", source))
    paired = {m[0][2:-1] for m in tokens if m[0].startswith("</b")}
    visible, starts, ends = [], [], []
    for token in tokens:
        value = token[0]
        if value.startswith("<") and _TAG.fullmatch(value):
            if value.startswith("</") or value[1:-1] in paired:
                continue
            value = "_"
        visible.append(value)
        starts.append(token.start())
        ends.append(token.end())
    flat = "".join(visible)
    bindings = {}
    for pos in re.finditer(r"https?://", flat, re.I):
        url = next((u for u in links if flat.startswith(u, pos.start())), None)
        if not url:
            continue
        left, right = starts[pos.start()], ends[pos.start() + len(url) - 1]
        if right < len(source) and (source[right].isalnum() or source[right] in "/_"):
            continue
        # Enclose the outer font runs if the link crosses style boundaries.
        # Leave any style shared with neighbouring prose on the original text.
        prefix = re.search(r"(<b\d+>)+$", source[:left])
        suffix = re.match(r"(</b\d+>)+", source[right:])
        candidates = [(left, right), (prefix.start() if prefix else left, right),
                      (left, right + (suffix.end() if suffix else 0)),
                      (prefix.start() if prefix else left, right + (suffix.end() if suffix else 0))]
        for a, b in candidates:
            literal = source[a:b]
            opened = [t[1:-1] for t in _TAG.findall(literal)
                      if not t.startswith("</") and t[1:-1] in paired]
            closed = [t[2:-1] for t in _TAG.findall(literal) if t.startswith("</")]
            if sorted(opened) == sorted(closed):
                bindings[url] = literal if url not in bindings else None
                break
    return {url: literal for url, literal in bindings.items() if literal}
