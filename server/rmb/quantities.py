"""Match explicit measured quantities in English input and Chinese output."""
from collections import Counter
from decimal import Decimal, DecimalException
import re
import unicodedata

# Use SI case for symbols. Convert only within the same physical dimension.
_UNIT_GROUPS = (
    ("percent", "1", "% percent percentage 百分比"),
    ("time", "1", "s sec second seconds 秒"),
    ("time", "0.001", "ms millisecond milliseconds 毫秒"),
    ("time", "0.000001", "μs microsecond microseconds 微秒"),
    ("frequency", "1", "Hz hertz 赫兹"),
    ("frequency", "1000", "kHz 千赫兹 千赫"),
    ("frequency", "1000000", "MHz 兆赫兹 兆赫"),
    ("frequency", "1000000000", "GHz 吉赫兹 吉赫"),
    ("length", "1", "m meter meters metre metres 米"),
    ("length", "0.001", "mm millimeter millimeters millimetre millimetres 毫米"),
    ("length", "0.01", "cm centimeter centimeters centimetre centimetres 厘米"),
    ("length", "1000", "km kilometer kilometers kilometre kilometres 千米 公里"),
    ("mass", "1", "kg kilogram kilograms 千克 公斤"),
    ("mass", "0.001", "g gram grams 克"),
    ("voltage", "1", "V volt volts 伏特 伏"),
    ("voltage", "0.001", "mV 毫伏"),
    ("power", "1", "W watt watts 瓦 瓦特"),
    ("power", "0.001", "mW 毫瓦"),
    ("power", "1000", "kW 千瓦"),
    ("temperature", "1", "°C 摄氏度"),
    ("db", "1", "dB 分贝"),
)
_UNITS = {alias: (dimension, Decimal(scale))
          for dimension, scale, aliases in _UNIT_GROUPS for alias in aliases.split()}
for alias in ("percentage point", "percentage points", "个百分点"):
    _UNITS[alias] = ("percentage_points", Decimal(1))
_NUMBER = r"[+-]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?"
_UNIT = "|".join(map(re.escape, sorted(_UNITS, key=len, reverse=True)))
_QUANTITY = re.compile(rf"(?<![A-Za-z0-9.])({_NUMBER})\s*({_UNIT})(?![A-Za-z0-9/])")
_PERCENT_PREFIX = re.compile(rf"百分之\s*({_NUMBER})")
# Papers sometimes spell a change in percentage points as "7.7% point"
# or "4.6% absolute improvement". Relative changes still use a separate unit.
_ABSOLUTE_PERCENT = re.compile(rf"({_NUMBER})\s*%\s*(?:points?\b|absolute\s+(?:improvement|increase|decrease)\b)", re.I)
_ABSOLUTE_PERCENT_ZH = re.compile(rf"绝对\s*(?:提升|提高|增加|降低|下降|改善|增幅|降幅)\s*[了为]?\s*({_NUMBER})\s*%")
_RANGE = re.compile(r"(?<=[\d%])\s*[-–—]\s*(?=\d)")
_BOUNDS = {
    "≤": ("no more than", "not more than", "at most", "no greater than", "≤", "<=", "至多", "最多", "不超过", "不高于", "小于等于"),
    "≥": ("no less than", "not less than", "at least", "≥", ">=", "至少", "最少", "不低于", "不少于", "大于等于"),
    "<": ("less than", "fewer than", "<", "低于", "少于", "小于"),
    ">": ("more than", "greater than", ">", "高于", "多于", "超过", "大于"),
}
_BOUND_ALIASES = {alias: bound for bound, aliases in _BOUNDS.items() for alias in aliases}
_BOUND_PREFIX = re.compile("|".join(map(re.escape, sorted(_BOUND_ALIASES, key=len, reverse=True))) + r"$")
_TAGGED_FRACTION = re.compile(r"(<b\d+>|\{v\d+\})\s*(\.\d+)")
_METRIC_SCORE = re.compile(r"(?<![\w.])([+-]?(?:\d+\.\d+|\.\d+))\s*(F1|BLEU|ROUGE(?:-[12L])?)\b", re.ASCII | re.I)

# These phrases specify a ratio of total costs. A statement about an increase
# or how often an expense occurs has a different meaning.
_TWOFOLD = r"(?:twice|(?:two|2)\s+times)"
_TOTAL_COST = re.compile(
    rf"\b(?:{_TWOFOLD}\s+as\s+(?:expensive|costly)\s+as|"
    rf"{_TWOFOLD}\s+the\s+(?:computational\s+)?cost\s+of|"
    rf"costs?\s+{_TWOFOLD}\s+as\s+much\s+as)\b", re.I)
_STYLE_TAG = re.compile(r"</?b\d+>", re.I)
_COST_TERM = re.compile(r"成本|开销|代价|费用|花费|造价|价格|价钱|耗资")
_TOTAL_COMPARISON = re.compile(r"(?:是|为|相当于|达到|达|等于|占|超过|不到|低于|高于|少于|多于|不及|并非)[^，,。；！？;!?]{0,90}?(?<![\d.十百千万])(?:两|二|2)倍")
_AMBIGUOUS_INCREASE = re.compile(r"(?:贵|高|增加|提高|增长|多)(?:出|了|约|大约|近|达|整整|足足|将近)*[两二2]倍")
_RATIO_QUALIFIERS = (
    (r"(?:at most|no more than|not more than)", r"至多|最多|不超过|不高于"),
    (r"(?:at least|no less than|not less than)", r"至少|不低于|不少于"),
    (r"(?:less than|under)", r"不到|低于|少于|不足|不及"),
    (r"(?:more than|over)", r"超过|高于|多于|大于"),
    (r"(?:about|around|roughly|approximately|nearly|almost)", r"大约|大致|约|近|接近"),
    (r"(?:not|n['’]t)", r"不是|并非|不等于"),
)


# In a comparison, "by 4% F1" describes the margin over another result.
# Keep the author's unit. The percentage alone does not decide whether
# the underlying table expresses a relative change or percentage points.
_MARGIN = re.compile(
    r"\b(?:outperform(?:s|ed|ing)?|surpass(?:es|ed|ing)?|exceed(?:s|ed|ing)?|beats?)\b"
    r"(?:(?![.;!?]\s)[^;!?]){1,100}?\bby\s*(\d+(?:\.\d+)?)\s*%", re.I
)
_ADDITIONAL_MARGIN = re.compile(r"\band\s+by\s*(\d+(?:\.\d+)?)\s*%", re.I)
_MARGIN_PREFIX = re.compile(
    r"(?:高出?|多出|提升|领先|超出|提高|增加|超越|改善|优势为|领先幅度为|差值为)"
    r"(?:了|近|约|超过|至少|至多|大约|将近|不到|整整|分别|约为)*$"
)
_MARGIN_SUFFIX = re.compile(r"(?:的)?(?:优势|领先幅度|差距|提升|提高|增幅|改善)")


def comparison_margins(source):
    text = _STYLE_TAG.sub("", unicodedata.normalize("NFKC", source))
    values = Counter()
    for match in _MARGIN.finditer(text):
        values[Decimal(match[1])] += 1
        following = re.split(r"[;!?]|\.(?:\s|$)", text[match.end():], maxsplit=1)[0]
        more = _ADDITIONAL_MARGIN.search(following[:120])
        if more:
            values[Decimal(more[1])] += 1
    return values


def margins_preserved(source, target):
    required = comparison_margins(source)
    if not required:
        return True
    plain = _STYLE_TAG.sub("", unicodedata.normalize("NFKC", target))
    plain = re.sub(r"\s+", "", _PERCENT_PREFIX.sub(r"\1%", plain))
    marked = Counter()
    for clause in re.split(r"[，,。;；!?！？]", plain):
        prior_end = None
        for amount in re.finditer(r"(?<![0-9.])(\d+(?:\.\d+)?)%", clause):
            prefix = clause[:amount.start()]
            explicit = _MARGIN_PREFIX.search(prefix) or _MARGIN_SUFFIX.match(clause[amount.end():])
            together = prior_end is not None and re.fullmatch(r"(?:和|及|与|、)", clause[prior_end:amount.start()])
            if explicit or together:
                marked[Decimal(amount[1])] += 1
                prior_end = amount.end()
            else:
                prior_end = None
    return not (required - marked)


def has_twofold_cost(text):
    return bool(_TOTAL_COST.search(_STYLE_TAG.sub("", text)))


def twofold_cost_preserved(source, target):
    original = _STYLE_TAG.sub("", source)
    ratios = list(_TOTAL_COST.finditer(original))
    if not ratios:
        return True
    required = Counter()
    for ratio in ratios:
        prefix = original[max(0, ratio.start() - 26):ratio.start()].rstrip()
        qualifier = next((k for k, (en, _) in enumerate(_RATIO_QUALIFIERS)
                          if re.search(en + r"$", prefix, re.I)), None)
        required[qualifier] += 1
    plain = re.sub(r"\s+", "", _STYLE_TAG.sub("", unicodedata.normalize("NFKC", target)))
    for clause in re.split(r"[。；;！？!?，,]", plain):
        if _COST_TERM.search(clause) and not _AMBIGUOUS_INCREASE.search(clause):
            for ratio in _TOTAL_COMPARISON.finditer(clause):
                # Restrict modifiers to this comparison rather than unrelated
                # prose following the multiplier.
                prefix = clause[:ratio.end()]
                qualifier = next((k for k, (_, zh) in enumerate(_RATIO_QUALIFIERS)
                                  if re.search(zh, prefix)), None)
                required[qualifier] -= 1
    return all(count <= 0 for count in required.values())


def _scores(text):
    text = unicodedata.normalize("NFKC", text).replace("−", "-")
    # PDF typesetting can wrap within a decimal immediately before a metric.
    text = re.sub(r"(?<=\d)\.\s*\n\s*(?=\d)", ".", text)
    text = re.sub(r"[\x00-\x1f\ufffd]", " ", text)
    result = {}
    for number, metric in _METRIC_SCORE.findall(text):
        result.setdefault(metric.upper(), set()).add(Decimal(number))
    return result


def changed_scores(source, output):
    """Find decimal scores replaced by a different explicit score for the same metric."""
    before, after = _scores(source), _scores(output)
    changes = []
    for metric, original in before.items():
        actual = after.get(metric, set())
        missing, added = sorted(original - actual), sorted(actual - original)
        if missing and added:
            changes.append(f"{metric} · 原文 {', '.join(map(str, missing))} · 译文 {', '.join(map(str, added))}")
    return changes


def _quantities(text):
    text = unicodedata.normalize("NFKC", text).replace("−", "-")
    text = _RANGE.sub(" 至 ", _PERCENT_PREFIX.sub(r"\1%", text))
    text = _ABSOLUTE_PERCENT.sub(r"\1 percentage points", text)
    text = _ABSOLUTE_PERCENT_ZH.sub(r"\1 个百分点", text)
    result = Counter()
    bounds = Counter()
    for match in _QUANTITY.finditer(text):
        number, unit = match.groups()
        dimension, scale = _UNITS[unit]
        try:
            value = Decimal(number.replace(",", "")) * scale
        except DecimalException:
            continue
        result[(dimension, value)] += 1
        prefix = text[max(0, match.start() - 24):match.start()].rstrip().lower()
        bound = _BOUND_PREFIX.search(prefix)
        if bound:
            bounds[(dimension, value, _BOUND_ALIASES[bound.group()])] += 1
    return result, bounds


def quantities_preserved(source, output):
    # A protected glyph can hold the integer part. BabelDOC inserts it back
    # immediately before the translated decimal suffix during typesetting.
    fractions = Counter(_TAGGED_FRACTION.findall(source))
    if fractions and fractions - Counter(_TAGGED_FRACTION.findall(output)):
        return False
    if changed_scores(source, output):
        return False
    measured, source_bounds = _quantities(source)
    if not measured:
        return True
    translated, target_bounds = _quantities(output)
    if measured - translated:
        return False
    # Free Chinese paraphrases may put the bound elsewhere. Reject a conflicting
    # explicit bound only when that measured value occurs once on either side.
    for (unit, value, bound) in source_bounds:
        if measured[unit, value] == translated[unit, value] == 1:
            if any((unit, value, other) in target_bounds for other in _BOUNDS if other != bound):
                return False
    return True
