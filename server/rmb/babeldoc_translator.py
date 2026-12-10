"""Guard the batch and single-paragraph callback contracts of BabelDOC 0.7.1."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import re
import threading
import time

from .config import ENGINE_PROMPT_VERSION
from .caption_relations import bind_citation_groups, bind_variable_roles, relation_hint, relation_problem
from .captions import caption_head, caption_problem, outcome_panel
from .identifiers import SourceIdentifiers, encode_identifiers, restore_identifiers
from .quantities import (bind_lower_cost, comparison_margins, has_twofold_cost, lower_cost_hint, lower_cost_problem,
                         margins_preserved, quantities_preserved, twofold_cost_preserved)
from .translator import ModelQuotaExceeded
from .tagged_recovery import PLACEHOLDER, cross_page_unit, recover_tagged_prose

BATCH_INPUT = "\n## Here is the input:\n\n"
SINGLE_INPUT = "\nNow translate the following text:\n\n"

_LITERAL_IDENTIFIER = re.compile(r"https?://[^\s<>]+|10\.\d{4,9}/[-._;()/:A-Z0-9]+|##[A-Z0-9_]+", re.I)
_NUMERIC_EXPRESSION = re.compile(r"(?=[\s\S]*[0-9])[0-9\s+−±×÷=<>≤≥.,:%‰/()\[\]–—-]+")
_CODE_NAME = r"[A-Za-z_][A-Za-z_0-9]*"
_METHOD_CALL = re.compile(rf"(?:{_CODE_NAME}\s*(?:←|:=|=)\s*)?"
                          rf"{_CODE_NAME}(?:-{_CODE_NAME})*(?:\.{_CODE_NAME})+"
                          rf"\(\s*(?:[\w.+-]+(?:\s*,\s*[\w.+-]+)*)?\s*\)", re.ASCII)
_ALPHANUMERIC_CODE = re.compile(r"[A-Za-z]{1,4}[0-9]{1,4}(?:[.-][A-Za-z0-9]{1,3}){1,2}")
_INCUMBENT_TRACE = re.compile(r"incumbent\s+(?:improvements?|traces?|solutions?|objectives?|trajector(?:y|ies))\b", re.I)
_OPTIMIZATION_CONTEXT = re.compile(r"\b(?:optimi[sz](?:er|ation)s?|trials?|hyperparameters?|solvers?|feasible\s+solutions?)\b", re.I)
_OFFICE_CONTEXT = re.compile(r"\b(?:elections?|presidents?|mayors?|governors?|officeholders?|senators?)\b", re.I)
_OFFICE_TRANSLATION = re.compile(r"现任|在任|任职者|在位者|现职")


def optimization_incumbent(text):
    if "incumbent" not in text.lower():
        return False
    plain = PLACEHOLDER.sub("", text)
    if _OFFICE_CONTEXT.search(plain):
        return False
    return bool(_INCUMBENT_TRACE.search(plain) or
                (re.search(r"\bincumbents?\b", plain, re.I) and _OPTIMIZATION_CONTEXT.search(plain)))


def literal_only(source):
    plain = PLACEHOLDER.sub("", source).strip()
    return bool(_LITERAL_IDENTIFIER.fullmatch(plain) or _NUMERIC_EXPRESSION.fullmatch(plain)
                or _METHOD_CALL.fullmatch(plain))


class ProviderUnavailable(RuntimeError):
    resumable = True

    def __init__(self, status):
        self.user_message = f"翻译接口暂时不可用（{status}），已保存通过校验的译文"
        super().__init__(self.user_message)


# BabelDOC can put each component of a single decimal in its own style span.
# Copy the source punctuation only when both tagged digit groups still match.
_STYLED_DECIMAL = re.compile(r"<b(\d+)>[0-9]+</b\1><b(\d+)>\.</b\2><b(\d+)>[0-9]+</b\3>")


def restore_styled_decimal(source, output):
    if not isinstance(output, str) or "。" not in output or "</b" not in source:
        return output
    for match in _STYLED_DECIMAL.finditer(source):
        decimal = match.group()
        output = output.replace(decimal.replace(">.<", ">。<"), decimal)
    return output


def restore_output(source, output, bindings):
    output = restore_identifiers(output, bindings)
    output = bind_citation_groups(source, restore_styled_decimal(source, output))
    return bind_lower_cost(source, bind_variable_roles(source, output))


def validate_output(source, output):
    if not isinstance(output, str) or not output.strip():
        return "empty_translation"
    if any(hint in output for hint in ("保留这项价格比较的双方", "原句的角色是", "原文后一句的来源关系是",
                                       "分图短标题仅描述", "将图注完整译为中文", "每个分图的指标、数值")):
        return "prompt_echo"
    if Counter(PLACEHOLDER.findall(source)) != Counter(PLACEHOLDER.findall(output)):
        return "placeholder_changed"
    if literal_only(source):
        return None if source.strip() == output.strip() else "identifier_changed"
    problem = caption_problem(source, output) or relation_problem(source, output) or lower_cost_problem(source, output)
    if problem:
        return problem
    if not quantities_preserved(source, output):
        return "quantity_changed"
    if not margins_preserved(source, output):
        return "comparison_margin_changed"
    if not twofold_cost_preserved(source, output):
        return "cost_ratio_changed"
    if optimization_incumbent(source) and _OFFICE_TRANSLATION.search(PLACEHOLDER.sub("", output)):
        return "optimization_term_changed"
    if len(output) > max(200, len(source) * 6):
        return "unexpected_expansion"
    prose = PLACEHOLDER.sub(" ", source).strip()
    target = PLACEHOLDER.sub(" ", output).strip()
    # A PDF may split a URL across lines immediately after a hyphen.
    url = re.sub(r"(?<=-)\s+", "", prose)
    if re.fullmatch(r"https?://[^\s<>]+", url):
        return None if url == re.sub(r"(?<=-)\s+", "", target) else "identifier_changed"
    if re.fullmatch(r"##[A-Za-z0-9_]+", prose):
        return None if prose == target else "identifier_changed"
    if prose.split() == target.split():
        # For a compact annotated code, accept only the exact tagged spelling.
        # The model can still translate ordinary word compounds such as "cost-based".
        if source.strip() == output.strip() and _ALPHANUMERIC_CODE.fullmatch(PLACEHOLDER.sub("", source).strip()):
            return None
        # An unchanged compact label such as "OpenAI GPT" contains an internal
        # case boundary. All-caps prose and ordinary title-case words still
        # need a translation. This exception never accepts a changed identifier.
        words = prose.split()
        if (len(words) <= 4 and any(re.search(r"[a-z][A-Z]", word) for word in words)
                and all(word.isupper() or re.fullmatch(r"[A-Za-z0-9]*[a-z][A-Z][A-Za-z0-9]*", word) for word in words)):
            return None
    prose = re.sub(r"https?://\S+|10\.\d{4,9}/\S+", "", prose)
    if re.search(r"[a-z]{2,}", prose) and not re.search(r"[\u3400-\u9fff]", output):
        return "not_translated"
    return None


def batch_sources(prompt):
    # The template appends precisely one JSON array. Markers inside the
    # serialized input strings are escaped and cannot act as delimiters.
    _, marker, payload = prompt.rpartition(BATCH_INPUT)
    if not marker:
        raise ValueError("missing_batch_input")
    items = json.loads(payload)
    if not isinstance(items, list) or not items:
        raise ValueError("invalid_batch_input")
    for index, item in enumerate(items):
        if (not isinstance(item, dict) or type(item.get("id")) is not int
                or item["id"] != index or not isinstance(item.get("input"), str)):
            raise ValueError("invalid_batch_input")
    return [item["input"] for item in items]


def checked_batch(sources, raw, bindings=None):
    """Null outputs ask the native engine to retry just those paragraph IDs."""
    try:
        fenced = None
        if isinstance(raw, str):
            fenced = re.fullmatch(r"```(?:json)?\s*([\s\S]*?)\s*```", raw.strip(), re.IGNORECASE)
        rows = json.loads(fenced.group(1) if fenced else raw)
    except (TypeError, ValueError):
        rows = None
    if not isinstance(rows, list):
        rows = []
    outputs = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        index = row.get("id")
        if type(index) is not int or not 0 <= index < len(sources):
            continue
        names = bindings[index] if bindings else {}
        value = restore_output(sources[index], row.get("output"), names)
        if index in outputs or validate_output(sources[index], value):
            value = None
        outputs[index] = value
    normalized = []
    for i, source in enumerate(sources):
        local_identifier = bindings and source.strip() in bindings[i].values()
        value = source if literal_only(source) or local_identifier else outputs.get(i)
        normalized.append({"id": i, "output": value})
    missing = sum(item["output"] is None for item in normalized)
    return json.dumps(normalized, ensure_ascii=False), missing


def make_translator(config, secret, check=lambda: None, source_pages=(), source_links=(), subscripts=None):
    source_pages = tuple(source_pages)
    identifiers = SourceIdentifiers(source_pages, source_links, subscripts)
    from babeldoc.translator.translator import BaseTranslator
    from openai import OpenAI

    class GuardedBabelTranslator(BaseTranslator):
        name = "rmb-glm"

        def __init__(self):
            super().__init__("English", "Simplified Chinese", ignore_cache=False)
            self.model = config["model"]
            self.glossary = config.get("glossary", "")
            for key in ("provider", "model", "baseUrl", "glossary", "targetLanguage"):
                self.add_cache_impact_parameters(key, config.get(key, ""))
            self.add_cache_impact_parameters("prompt", ENGINE_PROMPT_VERSION)
            self.client = OpenAI(base_url=config["baseUrl"], api_key=secret,
                                 timeout=45, max_retries=0)
            self.qps = float(config.get("qps", 4))
            self.lock = threading.Lock()
            self.next_call = 0.0
            self.provider_error = None
            self.kept_original = []
            self.metrics = {"requests": 0, "batchRequests": 0, "singleRequests": 0,
                            "correctiveRequests": 0, "fallbackCalls": 0, "transportRetries": 0,
                            "structuredRecoveryRequests": 0, "structuredRecoveries": 0,
                            "requestSeconds": 0.0, "rateWaitSeconds": 0.0,
                            "promptTokens": 0, "completionTokens": 0}

        def check_active(self):
            check()
            if self.provider_error:
                raise self.provider_error

        def _request_recovery(self, prompt):
            with self.lock:
                self.metrics["structuredRecoveryRequests"] += 1
            return self._request(prompt, False, corrective=True)

        def _request(self, prompt, batch, corrective=False):
            for attempt in range(2):
                try:
                    return self._send(prompt, batch, corrective)
                except Exception as exc:
                    self.check_active()
                    status = getattr(exc, "status_code", None)
                    transient = (status in (408, 409, 429) or isinstance(status, int) and status >= 500
                                 or type(exc).__name__ in ("APITimeoutError", "APIConnectionError"))
                    if transient and attempt == 0:
                        headers = getattr(getattr(exc, "response", None), "headers", {})
                        try:
                            delay = max(1.0, float(headers.get("retry-after", 1)))
                        except (ValueError, TypeError):
                            delay = 1.0
                        if delay <= 45:
                            with self.lock:
                                self.next_call = max(self.next_call, time.monotonic() + delay)
                                self.metrics["transportRetries"] += 1
                            continue
                    if status in (401, 403, 404, 429) or transient:
                        self.provider_error = ProviderUnavailable(status or "连接失败")
                        raise self.provider_error from None
                    return ""

        def _send(self, prompt, batch, corrective):
            waiting = time.monotonic()
            while True:
                self.check_active()
                with self.lock:
                    started = time.monotonic()
                    left = self.next_call - started
                    if left <= 0:
                        self.next_call = started + 1 / self.qps
                        break
                time.sleep(min(left, 0.1))
            with self.lock:
                self.metrics["rateWaitSeconds"] += started - waiting
                self.metrics["requests"] += 1
                self.metrics["batchRequests" if batch else "singleRequests"] += 1
                self.metrics["correctiveRequests"] += int(corrective)
            system = ("按用户给定的段落 ID 返回 JSON 数组，每项仅含 id 和 output。"
                      if batch else "按用户指示翻译为简体中文，仅返回译文本身。")
            system += "保持原意、术语、否定、比较方向和不确定性。逐段保留数值与单位的对应关系、公式占位符及格式标记。"
            if "⟦" in prompt:
                system += "逐字保留 ⟦ ⟧ 内标识符及其下划线。"
            if has_twofold_cost(prompt):
                system += ("遇到明确表示总成本为两倍的比较，写成“甲的成本是乙的两倍”。"
                           "甲和乙用原句中的对象，保留否定、约数和上下限。区别总成本与增量。")
            if comparison_margins(prompt):
                system += ("outperforms B by N% 中的 N% 是与 B 的差距。写清主体、比较对象、指标和各自的数据集，"
                           "例如“甲的指标比乙高 N%”。保留原单位，严格区分差值与绝对得分。")
            if optimization_incumbent(prompt):
                system += ("在求解器、试验或超参数优化语境中，incumbent 是迄今找到的最优可行解或当前最优配置。"
                           "incumbent improvement 指找到更优解，incumbent trace 指当前最优值随试验进程的变化。")
            if batch:
                items_to_check = batch_sources(prompt)
            else:
                items_to_check = [prompt.rpartition(SINGLE_INPUT)[2] if SINGLE_INPUT in prompt else prompt]
            hints = [(f"仅用于 id={i} 的段落。" if batch else "") + hint
                     for i, s in enumerate(items_to_check) if (hint := relation_hint(s) + lower_cost_hint(s))]
            if hints:
                system += "\n" + "\n".join(dict.fromkeys(hints))
            if any(outcome_panel(s) for s in items_to_check):
                system += ("分图短标题仅描述胜负或成败时，使用中性的“胜出情况”等表述。"
                           "原文未写明的次数、比例或百分比均不可补入标题。")
            if any(caption_head(s) for s in items_to_check):
                system += ("将图注完整译为中文，图号写作“图”加原编号。保留分图字母、范围、图例含义和引文；"
                           "每个分图的指标、数值、单位和条件必须对应原分图。")
            if self.glossary:
                system += "术语对照：" + self.glossary
            if corrective:
                system += "上次响应未通过校验，请逐项核对。"
            try:
                response = self.client.chat.completions.create(
                    model=self.model, temperature=0, max_tokens=8192,
                    extra_body={"thinking": {"type": "disabled"}},
                    messages=[{"role": "system", "content": system},
                              {"role": "user", "content": prompt}],
                )
                usage = getattr(response, "usage", None)
                if usage:
                    with self.lock:
                        self.metrics["promptTokens"] += getattr(usage, "prompt_tokens", 0) or 0
                        self.metrics["completionTokens"] += getattr(usage, "completion_tokens", 0) or 0
                choice = response.choices[0]
                return (choice.message.content or "").strip() if choice.finish_reason == "stop" else ""
            except Exception as exc:
                body = getattr(exc, "body", None)
                detail = body.get("error", body) if isinstance(body, dict) else {}
                if isinstance(detail, dict) and str(detail.get("code")) == "1308":
                    match = re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", str(detail.get("message", "")))
                    self.provider_error = ModelQuotaExceeded(match.group() if match else "")
                    raise self.provider_error from None
                raise
            finally:
                with self.lock:
                    self.metrics["requestSeconds"] += time.monotonic() - started

        def _translate(self, prompt, params, use_cache, llm):
            if prompt is None:
                return None
            self.check_active()
            batch = llm and bool((params or {}).get("request_json_mode"))
            sources = batch_sources(prompt) if batch else None
            source = prompt.partition(SINGLE_INPUT)[2] if llm and SINGLE_INPUT in prompt else prompt
            if llm and not batch:
                with self.lock:
                    self.metrics["fallbackCalls"] += 1
            with self.lock:
                self.translate_call_count += 1
            bindings = [identifiers.bindings(s) for s in sources] if batch else identifiers.bindings(source)
            if batch and all(literal_only(s) or s.strip() in names.values() for s, names in zip(sources, bindings)):
                return json.dumps([{"id": i, "output": s} for i, s in enumerate(sources)], ensure_ascii=False)
            if not batch and (literal_only(source) or source.strip() in bindings.values()):
                return source
            request_prompt = prompt
            if batch and any(bindings):
                prefix, marker, body = prompt.rpartition(BATCH_INPUT)
                items = json.loads(body)
                for item, names in zip(items, bindings):
                    item["input"] = encode_identifiers(item["input"], names)
                request_prompt = prefix + marker + json.dumps(items, ensure_ascii=False)
            elif not batch and bindings:
                prefix = prompt.partition(SINGLE_INPUT)[0] + SINGLE_INPUT if llm and SINGLE_INPUT in prompt else ""
                request_prompt = prefix + encode_identifiers(source, bindings)
            partial_key = None
            if batch and use_cache:
                partial_key = "rmb-partial:" + hashlib.sha256(prompt.encode()).hexdigest()
            if use_cache:
                cached = self.cache.get(prompt)
                if cached is not None:
                    if batch:
                        cached, missing = checked_batch(sources, cached, bindings)
                        valid = missing == 0
                    else:
                        cached = restore_output(source, cached, bindings)
                        valid = not validate_output(source, cached) and (not llm or cached != prompt)
                    if valid:
                        with self.lock:
                            self.translate_cache_call_count += 1
                        return cached
                if partial_key:
                    saved = self.cache.get(partial_key)
                    if saved is not None:
                        output, missing = checked_batch(sources, saved, bindings)
                        if missing < len(sources):
                            with self.lock:
                                self.translate_cache_call_count += 1
                            return output
            raw = self._request(request_prompt, batch)
            self.check_active()
            if batch:
                output, missing = checked_batch(sources, raw, bindings)
                if missing:
                    if partial_key and missing < len(sources):
                        successes = [item for item in json.loads(output) if item["output"] is not None]
                        self.cache.set(partial_key, json.dumps(successes, ensure_ascii=False))
                    return output
            else:
                output = restore_output(source, raw, bindings)
                problem = "prompt_echo" if llm and raw in (prompt, request_prompt) else validate_output(source, output)
                if problem:
                    retried = self._request(request_prompt, False, corrective=True)
                    output = restore_output(source, retried, bindings)
                    self.check_active()
                    problem = "prompt_echo" if llm and retried in (prompt, request_prompt) else validate_output(source, output)
                if problem == "placeholder_changed":
                    recovered = recover_tagged_prose(source, self._request_recovery, source_pages)
                    self.check_active()
                    if recovered is not None:
                        recovered = restore_output(source, recovered, bindings)
                        if not validate_output(source, recovered):
                            with self.lock:
                                self.metrics["structuredRecoveries"] += 1
                            output, problem = recovered, None
                if problem:
                    unit = cross_page_unit(source, source_pages) if problem == "quantity_changed" else None
                    with self.lock:
                        self.kept_original.append(unit or {"reason": problem, "excerpt": source[:80]})
                    return source
            if use_cache:
                self.cache.set(prompt, output)
            return output

        def llm_translate(self, text, ignore_cache=False, rate_limit_params=None):
            return self._translate(text, rate_limit_params, not (ignore_cache or self.ignore_cache), True)

        def translate(self, text, ignore_cache=False, rate_limit_params=None):
            return self._translate(text, rate_limit_params, not (ignore_cache or self.ignore_cache), False)

        def do_llm_translate(self, text, rate_limit_params=None):
            return self._translate(text, rate_limit_params, False, True)

        def do_translate(self, text, rate_limit_params=None):
            return self._translate(text, rate_limit_params, False, False)

    return GuardedBabelTranslator()
