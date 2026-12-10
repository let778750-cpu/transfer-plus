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

# "N times cheaper" in an explicit price/cost comparison denotes a reciprocal.
# Only these simple positive multipliers can be converted without choosing an
# order for a bound or guessing the meaning of a relative saving.
_CHEAPER = re.compile(r"(?:(?P<neg>not)\s+)?(?:(?P<approx>roughly|about|approximately|around|nearly)\s+)?"
                      r"(?P<n>[0-9]+(?:\.\d+)?)\s+times\s+cheaper\s+than\s+", re.I)
_ECONOMIC = re.compile(r"\b(?:price[ds]?|costs?|USD|dollars?|euros?|pounds?)\b|[$£€]", re.I)
_PRICES = re.compile(r"(?:costs?|priced\s+at|at)\s+(?:US)?\$\s*([0-9]+(?:\.\d+)?)\s+"
                     r"(?:versus|vs\.?|compared (?:with|to))\s+(?:US)?\$\s*([0-9]+(?:\.\d+)?)", re.I)
_ZH_DENOM = re.compile(r"(?<!\d)1\s*[/／]\s*([0-9]+(?:\.\d+)?)|([0-9]+(?:\.\d+)?)\s*分之[一1]")
_CHINESE_NUMS = "零一二三四五六七八九"


def _small_integer(n):
    if n != n.to_integral_value() or not 1 < n < 100:
        return ""
    tens, ones = divmod(int(n), 10)
    return (("" if tens == 1 else _CHINESE_NUMS[tens]) + "十" if tens else "") + (_CHINESE_NUMS[ones] if ones else "")


def _cost_comparisons(source):
    if "cheaper" not in source.lower():
        return []
    source = _STYLE_TAG.sub("", unicodedata.normalize("NFKC", source))
    result = []
    for m in _CHEAPER.finditer(source):
        prefix = source[max(0, m.start()-180):m.start()]
        if (Decimal(m["n"]) <= 1 or not _ECONOMIC.search(prefix)
                or re.search(r"(?:at least|at most|less than|more than|no more than|no less than|up to|over)\s*$", prefix, re.I)):
            continue
        prices = list(_PRICES.finditer(prefix))
        conflict = False
        if prices and not re.search(r"[!?;。；]|\.(?:\s|$)", prefix[prices[-1].end():]):
            first, second = map(Decimal, prices[-1].groups())
            if first and second:
                conflict = abs(second / first / Decimal(m["n"]) - 1) > Decimal("0.15")
        result.append((m, conflict))
    return result


def lower_cost_hint(source):
    hints = []
    for m, conflict in _cost_comparisons(source):
        if not conflict:
            qualification = ("并非" if m["neg"] else "") + ("约" if m["approx"] else "")
            hints.append(f"保留这项价格比较的双方：前者的成本{qualification}为后者的1/{m['n']}。")
    return "".join(hints)


def _named_comparator(match):
    return re.match(r"[A-Z][A-Za-z0-9_+-]*(?:\s+(?:[A-Z][A-Za-z0-9_+-]*|\d+(?:\.\d+)*))*",
                    match.string[match.end():])


def bind_lower_cost(source, output):
    """Resolve an ambiguous translated multiplier only for the exact named comparator."""
    if not isinstance(output, str):
        return output
    for match, conflict in _cost_comparisons(source):
        if conflict:
            continue
        ref = _named_comparator(match)
        if not ref:
            continue
        comparator = r"\s*".join(re.escape(w) for w in ref[0].split())
        ratio = re.escape(match["n"])
        phrase = re.compile(r"(?:其?(?:成本|价格|费用))?(?:并未|并不|并非|不)?比\s*(" + comparator +
                            r")\s*(?:的成本|的价格)?(?:更?便宜|低了)\s*(?:了)?\s*(?:约|大约|近|将近)?\s*" +
                            ratio + r"\s*倍")
        found = list(phrase.finditer(output))
        if len(found) == 1:
            hit = found[0]
            qualifier = ("并非" if match["neg"] else "") + ("约" if match["approx"] else "")
            fraction = match["n"] + "分之一" if "." not in match["n"] else "1/" + match["n"]
            repaired = "成本" + qualifier + "为" + hit[1] + "的" + fraction
            output = output[:hit.start()] + repaired + output[hit.end():]
    return output


def _reciprocal_cost(clause, match):
    n = Decimal(match["n"])
    fractions = [f for f in _ZH_DENOM.finditer(clause) if Decimal(f[1] or f[2]) == n]
    if chinese := _small_integer(n):
        fractions.extend(re.finditer(chinese + "分之一", clause))
    for fraction in fractions:
        left = clause[max(0, fraction.start()-100):fraction.start()]
        if not re.search(r"成本|开销|价格|费用|售价|代价|花费|价钱|造价|报价|单价", left):
            continue
        # When a comparator is printed as a scientific name, keep the
        # denominator on that side. A Chinese model/algorithm label is valid.
        if name := _named_comparator(match):
            aliases = {"Model": "(?:Model|模型)", "Algorithm": "(?:Algorithm|算法)"}
            ref = r"\s*".join(aliases.get(w, re.escape(w)) for w in name[0].split())
            if name[0] in ("A", "B"):
                ref = "(?:" + ref + "|" + ("甲" if name[0] == "A" else "乙") + ")"
            after_name = r"(?:\s|的|成本|价格|开销|费用|约|大约|仅|左右|为)*$"
            if not (re.search(ref + after_name, left) or re.search(r"(?:与|相较于|相对于)" + ref + r"\s*(?:相比|而言|比较)", left)):
                continue
        if bool(re.search(r"并非|没有|并不是|不是|并不|不等于", left)) != bool(match["neg"]):
            continue
        if match["approx"] and not re.search(r"约|大致|近似|接近|将近|差不多", left):
            continue
        # A decrease by 1/N is different from a total cost of 1/N.
        if re.search(r"(?:降低|下降|减少|节省|节约|低了)[^，,；;。]{0,24}$", left):
            continue
        return True
    return False


def lower_cost_problem(source, output):
    for match, conflict in _cost_comparisons(source):
        if conflict:
            return "source_cost_ratio_conflict"
        clauses = re.split(r"[。！？；;!?]", _STYLE_TAG.sub("", unicodedata.normalize("NFKC", output)))
        if any(re.search(r"(?:便宜|廉价|低了|低出|便宜了|降低了|减少了)\s*(?:约|近|大约|大致|将近)?"
                         r"\s*(?:[0-9.]+|[一二两三四五六七八九十百]+)\s*倍", c) for c in clauses):
            return "cost_ratio_changed"
        if not any(_reciprocal_cost(clause, match) for clause in clauses):
            return "cost_ratio_changed"
    return None
