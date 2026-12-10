"""Recover long scientific prose after two unsuccessful markup-preserving responses."""

from collections import Counter
import json
import re
import unicodedata
from .quantities import quantities_preserved

PLACEHOLDER = re.compile(
    r"\{\{\s*\d+\s*\}\}|\{[a-zA-Z_]\w*\}|</?b\d+>|<style\s+id=['\"]\d+['\"]>|</style>|</?code>|%[sd]|%%",
    re.IGNORECASE,
)

_MARK = re.compile(r"⟦R(\d+)⟧")
_FORMULA = re.compile(r"(?:(?<![\w])(?:[B-HJ-Zb-z]|[Α-Ωα-ω])\s*)?<b\d+>(?:\.\d+)?")
_NUMBER = re.compile(r"(?:(?<![A-Za-z0-9_.])[+−-])?\d+(?:\.\d+)*")


def _numbers(value):
    plain = unicodedata.normalize("NFKC", value).replace("−", "-")
    return Counter(_NUMBER.findall(plain))


def _recover_math(source, request):
    tags = PLACEHOLDER.findall(source)
    if len(set(tags)) != len(tags) or "⟦" in source or "⟧" in source:
        return None
    atoms = []

    def alias(m):
        atoms.append(m.group())
        return f"⟦R{len(atoms)}⟧"

    encoded = _FORMULA.sub(alias, source)
    prompt = (
        "将带数学对象的论文段落完整翻译为中文。⟦R数字⟧ 每个都是一个完整的原文数学表达式，"
        "在译文中各出现一次，不可向任何编号附加猜测的符号、数值、变量、单位。"
        "先辨认每个数学对象在原句中修饰的术语、主体和条件，再依照中文习惯组织句子，允许调整先后。"
        "不要抄原文以外的说明。仅发译文。\n\n" + encoded
    )
    out = request(prompt)
    if not isinstance(out, str) or Counter(_MARK.findall(out)) != Counter(
        str(i + 1) for i in range(len(atoms))
    ):
        return None
    plain = _MARK.sub("", out)
    if "⟦" in plain or "⟧" in plain or PLACEHOLDER.search(plain):
        return None
    free_text = _MARK.sub("", encoded)
    if _numbers(free_text) != _numbers(plain) or Counter(_VAR.findall(free_text)) != Counter(_VAR.findall(plain)):
        return None
    restored = _MARK.sub(lambda m: atoms[int(m[1]) - 1], out)
    return restored


_VAR = re.compile(r"(?<![A-Za-z0-9_-])[B-HJ-Zb-z](?![A-Za-z0-9_-])")
_WORD = re.compile(r"[A-Za-z]{2,}")
_CJK = re.compile(r"[\u3400-\u9fff]")


_DEFINITION = re.compile(
    r"(?P<prefix>(?:<b[0-9]+>\s*){0,2})<b(?P<style>[0-9]+)>"
    r"(?P<label>[A-Za-z][A-Za-z -]{1,55})</b(?P=style)>\s*:\s*(?P<body>[^<>]+)"
)


def _recover_definition(match, request):
    # A bold term followed by a plain definition carries one style boundary.
    # Keep the list marker and style locally, and translate the complete entry.
    label, body = match.group("label", "body")
    if not _WORD.search(body) or PLACEHOLDER.search(body):
        return None
    raw = request(
        "请完整翻译以下论文术语及其定义，按“术语：定义”输出单个条目。"
        "依据后面的定义给出该术语的中文名称，可在中文后括注原文。保留数值、单位和比较方向，仅输出译文。\n\n"
        + label + ": " + body
    )
    if not isinstance(raw, str) or PLACEHOLDER.search(raw):
        return None
    parts = re.split("[:：]", raw.strip(), maxsplit=1)
    if len(parts) != 2:
        return None
    title, text = (v.strip() for v in parts)
    if not title or len(title) > max(16, 2 * len(label)) or not _CJK.search(text):
        return None
    if _numbers(label) != _numbers(title) or _numbers(body) != _numbers(text):
        return None
    if Counter(_VAR.findall(body)) != Counter(_VAR.findall(text)) or not quantities_preserved(body, text):
        return None
    style = match["style"]
    return f"{match['prefix']}<b{style}>{title}</b{style}>：{text}"


def _recover_style(source, request):
    pieces = []
    editable = []
    text_pieces = []
    start = 0
    for tag in PLACEHOLDER.finditer(source):
        text_pieces.append(len(pieces))
        pieces.extend((source[start : tag.start()], tag.group()))
        start = tag.end()
    text_pieces.append(len(pieces))
    pieces.append(source[start:])
    schema = []
    for i in text_pieces:
        value = pieces[i]
        if not value:
            continue
        translatable = bool(_WORD.search(value))
        if translatable:
            editable.append(i)
        schema.append({"id": i, "translate": translatable, "text": value})
    if not editable or len(editable) > 64:
        return None
    prompt = (
        "请把分段的科研正文翻译为中文。本次是数学对象或格式复杂的段落修复。每个 [对象] 都是原PDF中的边界。"
        "本地排版器会在相邻文本片段之间放回原对象，既不准猜测它是什么，也不要在译文中重复公式。"
        "处于公式前后的学术文句可按原顺序翻成自然中文，例如分布种类在对应对象之后补上“分布”，变量及运算符务必仍相邻。"
        "阅读全文后，对 translate 为 true 的每个 id 单独填译文，只翻它自己的词句，切勿将数字、结论、变量、表号或引文移至别的 id。"
        "保留变量的大小写、全部数字、模型标识、比较方向、否定以及各自在本片段中的位置。"
        "跨样式拆分的姓氏允许沿用相应的原始拼写。若无法忠实分配则返回 []。"
        "只返回 JSON 数组，每项是一个 id 和 output。\n上下文："
        + PLACEHOLDER.sub("[对象]", source)
        + "\n片段："
        + json.dumps(schema, ensure_ascii=False)
    )
    raw = request(prompt)
    if isinstance(raw, str):
        fenced = re.fullmatch(r"```(?:json)?\s*([\s\S]*?)\s*```", raw.strip(), re.IGNORECASE)
        if fenced:
            raw = fenced[1]
    try:
        rows = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if (
        not isinstance(rows, list)
        or len(rows) != len(editable)
        or any(not isinstance(r, dict) or type(r.get("id")) is not int for r in rows)
        or {r["id"] for r in rows} != set(editable)
    ):
        return None
    for row in rows:
        slot = row["id"]
        original = pieces[slot]
        value = row.get("output")
        if not isinstance(value, str) or not value.strip() or PLACEHOLDER.search(value) or "[对象]" in value:
            return None
        value = value.strip()
        if _numbers(original) != _numbers(value):
            return None
        if Counter(_VAR.findall(original)) != Counter(_VAR.findall(value)) or not quantities_preserved(
            original, value
        ):
            return None
        if len(_WORD.findall(original)) >= 5 and not _CJK.search(value):
            return None
        if len(value) > max(24, len(original) * 4):
            return None
        pieces[slot] = (
            original[: len(original) - len(original.lstrip())] + value + original[len(original.rstrip()) :]
        )
    return "".join(pieces)


_WRAPPED_WORD = re.compile(r"(?<![A-Za-z0-9_-])([A-Za-z]{2,})- +([a-z]+)(?![A-Za-z0-9_-])")


def _confirmed_line_wraps(source, pages):
    """Only repair a split word printed at a real line end and attested whole."""
    def join(match):
        stem, suffix = match.groups()
        word = stem + suffix
        # A mathematical standalone letter must not be discarded just because
        # it follows a dash. Check both pieces against the printed document.
        split = re.compile(r"(?<![A-Za-z0-9_-])" + re.escape(stem) +
                           r"-[^\S\r\n]*\r?\n[^\S\r\n]*" + re.escape(suffix) + r"(?![A-Za-z0-9_-])")
        whole = re.compile(r"(?<![A-Za-z0-9_-])" + re.escape(word) + r"(?![A-Za-z0-9_-])", re.I)
        if any(split.search(page) for page in pages) and any(whole.search(page) for page in pages):
            return word
        return match.group()

    return _WRAPPED_WORD.sub(join, source) if pages else source


def cross_page_unit(source, pages):
    """Locate a measured unit split by pagination, without guessing its translation."""
    plain = PLACEHOLDER.sub("", source).rstrip()
    if not re.search(r"\b\d+(?:\.\d+)?\s+percentage$", plain, re.I):
        return None
    # The print order of a two-column page is not always the reading order.
    # Require an independently matching line ending and the next page's first
    # body line, allowing only repeated running heads and page numbers.
    anchors = plain.split()[-4:]
    suffix = re.compile(r"(?<!\w)" + r"\s+".join(re.escape(w) for w in anchors) + r"$")
    hits = []
    for i in range(len(pages) - 1):
        lines = [x.strip() for x in pages[i].splitlines() if x.strip()]
        if not any(suffix.search(line) for line in lines):
            continue
        heads = set(lines[:6])
        following = [x.strip() for x in pages[i + 1].splitlines() if x.strip()]
        for line in following[:8]:
            if line in heads or re.fullmatch(r"(?:Page\s+)?\d+(?:\s*(?:of|/)\s*\d+)?", line, re.I):
                continue
            if re.match(r"points?\s+(?:above|below|higher|lower|ahead|behind|more|less|over)\b", line, re.I):
                hits.append({"page": i + 1, "endPage": i + 2, "reason": "unit_across_pages",
                             "excerpt": " ".join(anchors) + " / " + line[:84]})
            break
    return hits[0] if len(hits) == 1 else None


def recover_tagged_prose(source, request, source_pages=()):
    """Recover long prose whose ordinary translations lost protected markup."""
    source = _confirmed_line_wraps(source, source_pages)
    prose = PLACEHOLDER.sub(" ", source)
    if len(_WORD.findall(prose)) < 12 or re.search(r'["\']\s*[, :]+\s*["\']', prose):
        return None
    tags = PLACEHOLDER.findall(source)
    if not tags or len(tags) > 128 or "[对象]" in source:
        return None
    if not all(re.fullmatch(r"</?b\d+>", tag) for tag in tags):
        return None
    if all(re.fullmatch(r"<b\d+>", tag) for tag in tags):
        return _recover_math(source, request)
    definition = _DEFINITION.fullmatch(source)
    if definition:
        restored = _recover_definition(definition, request)
        if restored is not None:
            return restored
    return _recover_style(source, request)
