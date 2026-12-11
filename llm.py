"""Unified LLM client supporting fast OpenAI-compatible APIs and local GGUF fallback."""

from __future__ import annotations

import re
from time import sleep

try:
    from loguru import logger
except ImportError:
    import logging

    logger = logging.getLogger(__name__)


GLOBAL_LLM = None
DEFAULT_LLM_TIMEOUT = 60.0
THINK_BLOCK_PATTERN = re.compile(r"<think>.*?</think>", flags=re.DOTALL | re.IGNORECASE)


def strip_thinking_tags(text: str | None) -> str:
    """Remove optional <think>...</think> reasoning blocks emitted by reasoning models."""
    cleaned = THINK_BLOCK_PATTERN.sub("", text or "")
    return cleaned.strip()


def is_chinese_language(lang: str | None) -> bool:
    normalized = (lang or "").strip().lower()
    return normalized in {"chinese", "zh", "zh-cn", "zh_cn", "zh-hans", "中文", "简体中文", "汉语"}


def build_tldr_messages(
    lang: str,
    title: str,
    abstract: str,
    introduction: str = "",
    conclusion: str = "",
) -> list[dict]:
    """Construct concise, technically faithful TLDR prompt messages."""
    sections = [
        f"Title: {title or ''}",
        f"Abstract: {abstract or ''}",
    ]
    if introduction:
        sections.append(f"Introduction:\n{introduction}")
    if conclusion:
        sections.append(f"Conclusion:\n{conclusion}")
    paper_body = "\n\n".join(sections)

    if is_chinese_language(lang):
        return [
            {
                "role": "system",
                "content": (
                    "你是一位严谨的科研文献助手。请根据论文信息，用简明、自然、专业术语准确的中文"
                    "总结核心内容（1-2句话，涵盖研究对象/问题、关键方法与主要结论或数值结果），"
                    "不要输出多余寒暄或标题前缀。"
                ),
            },
            {
                "role": "user",
                "content": f"请为以下论文生成简明中文 TL;DR 总结：\n\n{paper_body}",
            },
        ]

    target_lang = (lang or "English").strip() or "English"
    return [
        {
            "role": "system",
            "content": (
                "You are a rigorous scientific assistant. Summarize the paper accurately in 1-2 concise "
                "sentences covering the problem, method, and key finding, without preamble."
            ),
        },
        {
            "role": "user",
            "content": f"Generate a concise 1-2 sentence TL;DR summary in {target_lang} for:\n\n{paper_body}",
        },
    ]


def fallback_tldr(title: str, abstract: str, max_chars: int = 420) -> str:
    """Return a clean abstract excerpt when the LLM fails, preventing delivery abort."""
    cleaned = re.sub(r"\s+", " ", (abstract or "").strip())
    if not cleaned:
        return (title or "Summary unavailable.").strip()
    if len(cleaned) <= max_chars:
        return cleaned
    clipped = cleaned[:max_chars].rsplit(" ", 1)[0].rstrip(" ,;:")
    return (clipped or cleaned[:max_chars]) + "..."


def _http_status(exc: Exception) -> int | None:
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        return status
    response = getattr(exc, "response", None)
    code = getattr(response, "status_code", None)
    return code if isinstance(code, int) else None


def _is_response_format_unsupported(exc: Exception) -> bool:
    status = _http_status(exc)
    if status not in (400, 422):
        return False
    message = str(exc).lower()
    return "response_format" in message or "json_object" in message or "json mode" in message


class LLM:
    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        lang: str = "English",
        timeout: float = DEFAULT_LLM_TIMEOUT,
        max_retries: int = 3,
        client=None,
    ):
        self.model = model
        self.lang = lang or "English"
        self.timeout = float(timeout or DEFAULT_LLM_TIMEOUT)
        self.max_retries = max(1, int(max_retries))
        self.is_api = bool(api_key or client is not None)

        if client is not None:
            self.llm = client
        elif api_key:
            from openai import OpenAI

            self.llm = OpenAI(
                api_key=api_key,
                base_url=base_url or "https://api.openai.com/v1",
                timeout=self.timeout,
            )
        else:
            from llama_cpp import Llama

            self.llm = Llama.from_pretrained(
                repo_id="Qwen/Qwen2.5-3B-Instruct-GGUF",
                filename="qwen2.5-3b-instruct-q4_k_m.gguf",
                n_ctx=5_000,
                n_threads=4,
                verbose=False,
            )

    def generate(
        self,
        messages: list[dict],
        *,
        temperature: float = 0.0,
        max_tokens: int | None = None,
        json_mode: bool = False,
    ) -> str:
        if self.is_api:
            kwargs: dict = {
                "messages": messages,
                "temperature": temperature,
                "model": self.model,
            }
            if max_tokens is not None:
                kwargs["max_tokens"] = int(max_tokens)
            if json_mode:
                kwargs["response_format"] = {"type": "json_object"}

            response = None
            for attempt in range(self.max_retries):
                try:
                    response = self.llm.chat.completions.create(**kwargs)
                    break
                except Exception as exc:
                    if kwargs.get("response_format") and _is_response_format_unsupported(exc):
                        logger.warning("LLM provider rejected response_format=json_object; retrying without it.")
                        kwargs.pop("response_format", None)
                        response = self.llm.chat.completions.create(**kwargs)
                        break
                    status = _http_status(exc)
                    if status in (401, 403):
                        logger.error(f"LLM authentication failed (HTTP {status}): {exc}")
                        raise
                    logger.error(f"LLM API attempt {attempt + 1}/{self.max_retries} failed: {exc}")
                    if attempt == self.max_retries - 1:
                        raise
                    sleep(min(2 ** (attempt + 1), 16))

            content = response.choices[0].message.content if response and response.choices else ""
            return strip_thinking_tags(content)

        response = self.llm.create_chat_completion(messages=messages, temperature=temperature)
        content = response["choices"][0]["message"]["content"]
        return strip_thinking_tags(content)


def set_global_llm(
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    lang: str = "English",
    timeout: float = DEFAULT_LLM_TIMEOUT,
) -> LLM:
    global GLOBAL_LLM
    GLOBAL_LLM = LLM(
        api_key=api_key,
        base_url=base_url,
        model=model,
        lang=lang,
        timeout=timeout,
    )
    return GLOBAL_LLM


def get_llm() -> LLM:
    if GLOBAL_LLM is None:
        logger.info("No global LLM found, creating a default one. Use `set_global_llm` to set a custom one.")
        set_global_llm()
    return GLOBAL_LLM
