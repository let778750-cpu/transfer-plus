"""Guard the batch and single-paragraph callback contracts of BabelDOC 0.7.1."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import re
import threading
import time

from .config import ENGINE_PROMPT_VERSION
from .quantities import quantities_preserved
from .translator import ModelQuotaExceeded

PLACEHOLDER = re.compile(
    r"\{\{\s*\d+\s*\}\}|\{[a-zA-Z_]\w*\}|</?b\d+>|<style\s+id=['\"]\d+['\"]>|</style>|</?code>|%[sd]|%%",
    re.IGNORECASE,
)
BATCH_INPUT = "\n## Here is the input:\n\n"
SINGLE_INPUT = "\nNow translate the following text:\n\n"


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


def validate_output(source, output):
    if not isinstance(output, str) or not output.strip():
        return "empty_translation"
    if Counter(PLACEHOLDER.findall(source)) != Counter(PLACEHOLDER.findall(output)):
        return "placeholder_changed"
    if not quantities_preserved(source, output):
        return "quantity_changed"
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


def checked_batch(sources, raw):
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
        value = restore_styled_decimal(sources[index], row.get("output"))
        if index in outputs or validate_output(sources[index], value):
            value = None
        outputs[index] = value
    normalized = [{"id": i, "output": outputs.get(i)} for i in range(len(sources))]
    missing = sum(item["output"] is None for item in normalized)
    return json.dumps(normalized, ensure_ascii=False), missing


def make_translator(config, secret, check=lambda: None):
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
                            "requestSeconds": 0.0, "rateWaitSeconds": 0.0,
                            "promptTokens": 0, "completionTokens": 0}

        def check_active(self):
            check()
            if self.provider_error:
                raise self.provider_error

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
            partial_key = None
            if batch and use_cache:
                partial_key = "rmb-partial:" + hashlib.sha256(prompt.encode()).hexdigest()
            if use_cache:
                cached = self.cache.get(prompt)
                if cached is not None:
                    if batch:
                        cached, missing = checked_batch(sources, cached)
                        valid = missing == 0
                    else:
                        cached = restore_styled_decimal(source, cached)
                        valid = not validate_output(source, cached) and (not llm or cached != prompt)
                    if valid:
                        with self.lock:
                            self.translate_cache_call_count += 1
                        return cached
                if partial_key:
                    saved = self.cache.get(partial_key)
                    if saved is not None:
                        output, missing = checked_batch(sources, saved)
                        if missing < len(sources):
                            with self.lock:
                                self.translate_cache_call_count += 1
                            return output
            raw = self._request(prompt, batch)
            self.check_active()
            if batch:
                output, missing = checked_batch(sources, raw)
                if missing:
                    if partial_key and missing < len(sources):
                        successes = [item for item in json.loads(output) if item["output"] is not None]
                        self.cache.set(partial_key, json.dumps(successes, ensure_ascii=False))
                    return output
            else:
                output = restore_styled_decimal(source, raw)
                problem = "prompt_echo" if llm and raw == prompt else validate_output(source, raw)
                if problem:
                    output = restore_styled_decimal(source, self._request(prompt, False, corrective=True))
                    self.check_active()
                    problem = "prompt_echo" if llm and output == prompt else validate_output(source, output)
                if problem:
                    with self.lock:
                        self.kept_original.append({"reason": problem, "excerpt": source[:80]})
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
