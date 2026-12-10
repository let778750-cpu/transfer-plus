"""Validate explicit object–symbol and citation-group relationships in scientific prose."""
import re

from .captions import plain

_TERMS = {
    "instance": ("实例", "算例", "样本", "案例"), "problem": ("问题", "题目"),
    "dataset": ("数据集",), "sample": ("样本", "采样点"), "group": ("组", "组别", "群组"),
    "trial": ("试验", "实验"), "iteration": ("迭代", "轮次"), "model": ("模型",),
    "task": ("任务",), "class": ("类别", "类"), "cluster": ("簇", "聚类"),
}
_NOUN = "|".join(_TERMS)
_VAR = r"([A-Za-zα-ωΑ-Ω])"
_PAIR = re.compile(rf"\b({_NOUN})\s+{_VAR}\s+(?:of|in|from)\s+({_NOUN})\s+{_VAR}(?![A-Za-z0-9_])", re.I)
_TOKEN = r"(?:<b\d+>|[a-zA-Z][a-zA-Z0-9_+-]*)"
_JOIN = r"(?:\s*,\s*(?:and\s+)?|(?:\s+|(?<=>))and\s+)"
_GROUP = rf"{_TOKEN}(?:{_JOIN}{_TOKEN})*"
_CITATION = r"(?:<b\d+>|\[\s*\d+(?:\s*[,–-]\s*\d+)*\s*\])"
_REL = re.compile(
    rf"(?P<first>{_GROUP})\s+(?:is|are|was|were)\s+(?P<verb>adapted|derived|obtained|taken)\s+from\s+"
    rf"(?P<material>code|data)\s+(?:provided|reported|published)\s+in\s+(?P<c1>{_CITATION})"
    rf"\s*[,;]\s*(?:and\s+)?(?P<second>{_GROUP})(?:\s+|(?<=>))from\s+(?P=material)\s+"
    rf"(?:provided|reported|published)\s+in\s+(?P<c2>{_CITATION})\s*[.]?\s*$")
_TAGS = re.compile(r"</?b\d+>", re.I)
_ZH_VERB = {"adapted": "改编自", "derived": "源自", "obtained": "取自", "taken": "取自"}
_ZH_MATERIAL = {"code": "代码", "data": "数据"}


def _group_names(value):
    names = re.split(_JOIN, value)
    if all(name.startswith("<b") or name.isupper() or re.search(r"[0-9]|[a-z][A-Z]", name) for name in names):
        return names
    return []


def _parallel_source(source):
    if "from" not in source or "provided in" not in source and "reported in" not in source and "published in" not in source:
        return None
    # Restrict to a complete final sentence with bare scientific names and two
    # explicit citations. Native math tokens can represent names or a citation.
    start = max(source.rfind(". "), source.rfind("; ")) + 2 if ". " in source or "; " in source else 0
    # A semicolon often separates the two arms of the same parallel sentence.
    for offset in dict.fromkeys((start, source.rfind(". ") + 2 if ". " in source else 0)):
        match = _REL.fullmatch(source, offset)
        if not match:
            continue
        first, second = _group_names(match["first"]), _group_names(match["second"])
        if first and second and match["c1"] != match["c2"]:
            def clause(names, cite):
                return "、".join(names) + _ZH_VERB[match["verb"]] + cite + "提供的" + _ZH_MATERIAL[match["material"]]
            return offset, first[0], clause(first, match["c1"]) + "，" + clause(second, match["c2"]) + "。"
    return None


def bind_citation_groups(source, output):
    """Reconstruct only a source-parseable parallel attribution after its translated lead."""
    if not isinstance(output, str):
        return output
    rel = _parallel_source(source)
    if not rel:
        return output
    start, first, fixed = rel
    if not start:
        return fixed
    # The old translation can put the right tokens in the wrong clause. Keep
    # its independent preceding sentence exactly; rebuild both attributions.
    anchor = re.compile(r"(?:[。.!?！？]\s*)" + re.escape(first) + r"(?![A-Za-z0-9_])")
    matches = list(anchor.finditer(output))
    if len(matches) != 1:
        return output
    stop = output.index(first, matches[0].start())
    prefix = output[:stop]
    if (not re.search(r"[\u3400-\u9fff]", prefix)
            or sorted(_TAGS.findall(prefix)) != sorted(_TAGS.findall(source[:start]))):
        return output
    return prefix + fixed


def _pairs(source):
    if not any(prep in source for prep in (" of ", " in ", " from ")):
        return []
    return [m.groups() for m in _PAIR.finditer(plain(source))
            if m[1].lower() != m[3].lower() and m[2] != m[4]]


def relation_hint(source):
    prompts = []
    for child, i, parent, p in _pairs(source):
        child, parent = _TERMS[child.lower()][0], _TERMS[parent.lower()][0]
        prompts.append(f"原句的角色是{parent} {p} 中的{child} {i}；可写作“{child} {i}（属于{parent} {p}）”。")
    if rel := _parallel_source(source):
        prompts.append("原文后一句的来源关系是：" + rel[2])
    return "".join(dict.fromkeys(prompts))


def _role_ok(text, role, var):
    word = "(?:" + "|".join(_TERMS[role.lower()]) + ")"
    symbol = re.escape(var)
    direct = word + rf"\s*(?:为|是|记作|编号为|编号|标记为)?\s*[(]?\s*{symbol}(?![A-Za-z0-9_])"
    preceding = rf"(?<![A-Za-z0-9_]){symbol}\s*(?:号|组|类|次|个|轮|的|对应的)?\s*" + word
    return bool(re.search(direct + "|" + preceding, text))


def _styled_symbol(text, pos):
    """A complete style span travels with its single visible variable."""
    left = re.search(r"<b(\d+)>\s*$", text[:pos])
    if left:
        right = re.match(rf"\s*</b{left[1]}>", text[pos+1:])
        if right:
            return left.start(), pos + 1 + right.end()
    return pos, pos + 1


def bind_variable_roles(source, output):
    if not isinstance(output, str):
        return output
    for child, i, parent, p in _pairs(source):
        # Narrow repair: the two clearly named roles and both original symbols
        # occur together, in a single possessive/locative phrase, exactly reversed.
        tokens = [t for t in re.finditer(r"</?b\d+>|([\s\S])", output) if t[1]]
        flat = "".join(t[1] for t in tokens)
        a, b = "|".join(_TERMS[parent.lower()]), "|".join(_TERMS[child.lower()])
        join = r"(?![A-Za-z0-9_])[\s的在上中下内所属于对应、()（）]*"
        flipped = rf"(?:{a})\s*({re.escape(i)}){join}(?:{b})\s*({re.escape(p)})(?![A-Za-z0-9_])"
        matches = list(re.finditer(flipped, flat))
        if len(matches) != 1:
            continue
        match = matches[0]
        start1, end1 = _styled_symbol(output, tokens[match.start(1)].start())
        start2, end2 = _styled_symbol(output, tokens[match.start(2)].start())
        output = (output[:start1] + output[start2:end2] + output[end1:start2]
                  + output[start1:end1] + output[end2:])
    return output


def relation_problem(source, target):
    rel = _parallel_source(source)
    if rel and not target.rstrip().endswith(rel[2]):
        return "caption_citation_changed"
    pairs = _pairs(source)
    if pairs:
        target = plain(target)
        for term, i, owner, p in pairs:
            if not _role_ok(target, term, i) or not _role_ok(target, owner, p):
                return "variable_role_changed"
    return None
