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
