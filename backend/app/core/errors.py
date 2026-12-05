import asyncio
from collections.abc import Iterator
from dataclasses import dataclass

import aiohttp
import httpx

RATE_LIMIT_MESSAGE = "Превышен лимит запросов к Gemini API, попробуйте позже"
REGION_MESSAGE = "Gemini API недоступен из вашего региона. Укажите HTTPS_PROXY в .env или включите VPN"
INVALID_KEY_MESSAGE = "Неверный GOOGLE_API_KEY. Проверьте ключ в .env"
MODEL_NOT_FOUND_MESSAGE = "Модель не найдена. Проверьте CHAT_MODEL и EMBEDDING_MODEL в .env"
NETWORK_MESSAGE = "Нет связи с Gemini API. Проверьте сеть и HTTPS_PROXY"


@dataclass(frozen=True)
class ClassifiedError:
    status_code: int
    message: str


class LlmErrorClassifier:
    _NETWORK_ERRORS: tuple[type[BaseException], ...] = (
        httpx.ConnectError,
        httpx.ProxyError,
        httpx.TimeoutException,
        aiohttp.ClientConnectionError,
        asyncio.TimeoutError,
    )

    def classify(self, error: BaseException) -> ClassifiedError:
        chain = list(self._iterate_chain(error))
        codes = {code for code in map(self._status_code, chain) if code is not None}
        text = " ".join(map(self._text, chain))

        if 429 in codes:
            return ClassifiedError(503, RATE_LIMIT_MESSAGE)
        if "location is not supported" in text:
            return ClassifiedError(502, REGION_MESSAGE)
        if codes & {401, 403} or (400 in codes and "api key not valid" in text):
            return ClassifiedError(502, INVALID_KEY_MESSAGE)
        if 404 in codes:
            return ClassifiedError(502, MODEL_NOT_FOUND_MESSAGE)
        if any(isinstance(link, self._NETWORK_ERRORS) for link in chain):
            return ClassifiedError(502, NETWORK_MESSAGE)
        return ClassifiedError(502, f"Ошибка обращения к Gemini API: {type(error).__name__}")

    @staticmethod
    def _iterate_chain(error: BaseException | None) -> Iterator[BaseException]:
        seen: set[int] = set()
        pending: list[BaseException] = [error] if error is not None else []
        while pending:
            current = pending.pop(0)
            if id(current) in seen:
                continue
            seen.add(id(current))
            yield current
            pending.extend(cause for cause in (current.__cause__, current.__context__) if cause is not None)

    @staticmethod
    def _status_code(error: BaseException) -> int | None:
        for attribute in ("code", "status_code"):
            value = getattr(error, attribute, None)
            if isinstance(value, int) and not isinstance(value, bool):
                return value
        return None

    @staticmethod
    def _text(error: BaseException) -> str:
        extra = (getattr(error, "message", None), getattr(error, "status", None))
        parts = [str(error)] + [str(value) for value in extra if value]
        return " ".join(parts).lower()
