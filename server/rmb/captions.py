"""Checks shared by caption translation and the rendered-PDF audit."""
from collections import Counter
import re
import unicodedata

from .quantities import quantities_preserved

_STYLE = re.compile(r"</?b\d+>|<style\s+id=['\"]\d+['\"]>|</style>", re.I)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_ID = r"(?:[A-Z]{1,3}[.\-]?)?\d+(?:[.\-]\d+)*(?:[a-z](?![a-z]))?"
_EN = rf"(?:(?P<group>supplement(?:ary|al)|extended\s+data)\s+)?(?:figure|fig\.?)\s*(?P<num>{_ID})"
_ZH = rf"(?P<group>补充材料|补充|附录|附|扩展数据|扩展)?\s*(?:图)\s*(?P<num>{_ID})"
_SOURCE = re.compile(rf"^\s*{_EN}(?=\s*(?:[:|—–]|\.(?!\d)|$))", re.I)
_TARGET = re.compile(rf"^\s*{_ZH}(?![A-Za-z0-9]|\.\d)", re.I)
_DELIMITER = re.compile(r"^\s*[:|.。—–]\s*")
_HAN = re.compile(r"[\u3400-\u9fff]")
_EN_WORD = re.compile(r"(?<![A-Za-z])[A-Za-z]*[a-z]{2,}[A-Za-z]*(?![A-Za-z])")
_PANEL = re.compile(
    r"\(([a-z](?:\s*[-–—至]\s*[a-z])?)\)"
    r"|(?:^|(?<=[.;:|。；]))\s*([a-z])\s*[,、]", re.I)
_SPLIT_RANGE = re.compile(r"\(([a-z])\)\s*[-–—至]\s*\(([a-z])\)", re.I)
_ACRONYM = re.compile(r"(?<![A-Za-z0-9])(?:[A-Z]{2,}[A-Z0-9]*)(?![A-Za-z0-9])")
_VISUAL = re.compile(r"\b(red|green|blue|black|white|orange|purple|yellow|gr[ae]y)\s+"
                     r"(?:solid\s+|dashed\s+|dotted\s+)?(?:curves?|lines?|bars?|dots?|boxes?|markers?)\b", re.I)
_COLORS = {"red": "红", "green": "绿", "blue": "蓝", "black": "黑", "white": "白",
           "orange": "橙", "purple": "紫", "yellow": "黄", "grey": "灰", "gray": "灰"}
_OUTCOME_PANEL = re.compile(r"^\s*\([a-z]\)\s*(?:wins?|losses|failures|successes)\s+"
                            r"(?:on|under|by|across|against|for)\s+[^:.;!?]{1,75}[.]?\s*$", re.I)
_EXPLICIT_SCALE = re.compile(r"\b(?:counts?|numbers?|ratios?|percent(?:age)?s?|rates?|fractions?)\b|%", re.I)
_ADDED_SCALE = re.compile(r"次数|个数|计数|百分比|百分率|百分数|比率|占比|比例|胜率|失败率|成功率")
_WORD_TAIL = re.compile(r"(?<![A-Za-z])(?:ying|tion|tions|ment|ments|ness|izing)(?![A-Za-z])")


def plain(text):
    return _CONTROL.sub(" ", _STYLE.sub("", unicodedata.normalize("NFKC", text)))


def caption_head(source):
    return _SOURCE.match(plain(source))


def outcome_panel(source):
    text = plain(source)
    return _OUTCOME_PANEL.fullmatch(text) and not _EXPLICIT_SCALE.search(text)


def _id(match):
    group = (match["group"] or "").lower()
    if group in ("supplementary", "supplemental", "补充材料", "补充", "附", "附录"):
        group = "supplement"
    elif group:
        group = "extended"
    return group, match["num"].casefold()


def _content(match):
    return _DELIMITER.sub("", match.string[match.end():], count=1).strip()


def _literal_title(source_body, target_body):
    title = source_body.strip(". ")
    return (title == target_body.strip("。. ") and " " not in title
            and bool(re.search(r"[a-z][A-Z]|[A-Z]{2}|\d", title)))


def _panels(body):
    body = _SPLIT_RANGE.sub(r"(\1-\2)", body)
    matches = list(_PANEL.finditer(body))
    labels, sections = Counter(), {}
    for i, marker in enumerate(matches):
        value = re.sub(r"\s+", "", marker[1] or marker[2]).casefold()
        group = (value,)
        if len(value) == 3 and ord(value[0]) <= ord(value[-1]):
            group = tuple(chr(c) for c in range(ord(value[0]), ord(value[-1]) + 1))
        labels.update(group)
        end = matches[i+1].start() if i+1 < len(matches) else len(body)
        sections[group] = body[marker.end():end].strip()
    return labels, sections


def caption_problem(source, target):
    head = caption_head(source)
    if not head:
        if outcome_panel(source) and _ADDED_SCALE.search(plain(target)):
            return "caption_panel_changed"
        return None
    translated = _TARGET.match(plain(target))
    if not translated or _id(head) != _id(translated):
        return "caption_number_changed"
    source_body, target_body = _content(head), _content(translated)
    if source_body and not target_body:
        return "caption_text_missing"
    if _EN_WORD.search(source_body) and not _HAN.search(target_body):
        # A standalone model name can be the entire caption.
        if not _literal_title(source_body, target_body):
            return "caption_text_missing"
    before, parts = _panels(source_body)
    after, translations = _panels(target_body)
    # Other isolated parenthesised letters may be variables and Roman numerals.
    if not ({"a", "b"} & before.keys()):
        return None
    if before != after:
        return "caption_panel_changed"
    if (len(parts) < 2 or any(n > 1 for n in before.values()) or parts.keys() != translations.keys()
            or any(not _HAN.search(part) and not _EN_WORD.search(part) for part in translations.values())):
        return None
    # Different panel order is legitimate. Compare by printed panel identity.
    # With postfix descriptions the final marker has no body, so this branch
    # deliberately falls back to the marker inventory above.
    for key, text in parts.items():
        other = translations[key]
        if not quantities_preserved(text, other):
            return "caption_panel_changed"
        for name in _ACRONYM.findall(text):
            if (name not in other and all(name not in s for k, s in parts.items() if k != key)
                    and any(name in s for k, s in translations.items() if k != key)):
                return "caption_panel_changed"
        for color in _VISUAL.findall(text):
            expected = _COLORS[color.lower()]
            if expected not in other and any(c in other for c in _COLORS.values()):
                return "caption_panel_changed"
    return None


def _lines(page):
    import pymupdf
    flags = pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES
    for block in page.get_text("dict", flags=flags)["blocks"]:
        lines = block.get("lines", [])
        for i, line in enumerate(lines):
            if line["dir"][0] < .98:
                continue
            text = plain("".join(span["text"] for span in line["spans"])).strip()
            yield line["bbox"], text, lines[i+1:i+3]


def _near(box, other):
    x, y, right, bottom = box
    xx, yy, rr, bb = other
    overlap = min(right, rr) - max(x, xx)
    return (overlap >= min(right - x, rr - xx) * .35 and
            abs((yy + bb) - (y + bottom)) <= max(10, 2 * max(bottom - y, bb - yy)))


def _detached_word_tail(source, rect, candidates):
    """An isolated letter at its old coordinates can be the unremoved end of a word."""
    import pymupdf as fitz
    area = fitz.Rect(rect) + (-1, -1, 1, 1)
    tails = [(box, text) for box, text, _ in candidates
             if re.fullmatch(r"[a-z]{1,2}", text) and area.contains(fitz.Rect(box))]
    if not tails:
        return False
    for left, top, right, bottom, word, *_ in source.get_text("words", clip=area):
        if re.fullmatch(r"[a-z]{4,}", word) and any(
                word.endswith(tail) and box[0] > left + 1
                and max(abs(box[1] - top), abs(box[2] - right), abs(box[3] - bottom)) < .6
                for box, tail in tails):
            return True
    return False


def audit_caption_page(source, output, caption_boxes=(), figures=()):
    """Match a printed caption lead to its Chinese counterpart near the original baseline."""
    import pymupdf as fitz
    from .figure_artwork import figure_boxes_on_page

    known = figure_boxes_on_page(source, caption_boxes)
    source_lines = list(_lines(source))
    originals, issues = [], []
    for box, text, following in source_lines:
        head = _SOURCE.match(text)
        if not head:
            continue
        anchored = any((r + (-2, -2, 2, 2)).contains(fitz.Rect(box)) for r in known)
        if not _DELIMITER.match(text[head.end():]) and not anchored:
            continue
        # A lone “Fig. 1.” at the end of a body line can be a citation. Only
        # audit a number printed by itself when its caption layout corroborates it.
        if not _content(head) and not anchored:
            continue
        originals.append((box, head, text, following))
    artwork = figure_boxes_on_page(source, figures)
    if artwork:
        for r in known:
            if (not r.is_empty and not source.get_text("words", clip=r + (-1,-1,1,1))
                    and any(min(r.x1, f.x1) - max(r.x0, f.x0) >= min(r.width, f.width) * .4
                            and min(abs(r.y0 - f.y1), abs(r.y1 - f.y0)) <= max(20, r.height)
                            for f in artwork)):
                issues.append({"type": "figure_caption_review", "reason": "figure_caption_no_text",
                               "page": source.number + 1, "region": list(r)})
    if not originals:
        return issues
    candidates = list(_lines(output))
    for rect, head, excerpt, following in originals:
        caption_area = next((box | fitz.Rect(rect) for box in known
                             if (box + (-2, -2, 2, 2)).contains(fitz.Rect(rect))), rect)
        if _detached_word_tail(source, caption_area, candidates):
            issues.append({"type": "figure_caption_review", "reason": "source_word_split_between_paragraphs",
                           "page": source.number + 1, "excerpt": excerpt[:140], "region": list(rect)})
            continue
        found = False
        for box, target, next_lines in candidates:
            if not _near(rect, box):
                continue
            result_head = _TARGET.match(target)
            if not result_head or _id(result_head) != _id(head):
                continue
            if _content(head) and not _content(result_head) and not next_lines:
                continue
            # If text starts on the second line, it must belong to this same block.
            extra = " ".join("".join(s["text"] for s in line["spans"]) for line in next_lines)
            body = _content(result_head) + " " + extra
            source_body = _content(head) + " " + " ".join(
                "".join(s["text"] for s in line["spans"]) for line in following)
            # An engine sometimes splits a styled source word and leaves its
            # untranslated suffix beside Chinese. Require evidence for the full
            # English word and exclude suffixes already printed on their own.
            if any(re.search(r"\b[A-Za-z]{2,}" + tail + r"\b", source_body, re.I) and
                   not re.search(r"\b" + tail + r"\b", source_body, re.I)
                   for tail in _WORD_TAIL.findall(body)):
                continue
            if _EN_WORD.search(source_body) and not _HAN.search(body):
                if not _literal_title(source_body, body):
                    continue
            found = True
            break
        if not found:
            issues.append({"type": "figure_caption_review", "page": source.number + 1,
                           "excerpt": excerpt[:140], "region": list(rect)})
    return issues
