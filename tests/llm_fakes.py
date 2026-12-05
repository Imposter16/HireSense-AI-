"""Offline fakes for provider tests. No network and no API key are used."""

from __future__ import annotations

from typing import Mapping, Sequence

from hiresense.services.llm_service import LLMResponse, LLMStats

VALID_RESUME_JSON = (
    '{"candidate_name":"Jane Doe","email":"jane@example.com",'
    '"phone":"9876543210","total_experience_years":2.0,'
    '"fit_score":70,"fit_reason":"Relevant backend experience.",'
    '"employment_history":[{"title":"Backend Engineer",'
    '"company":"Example Corp","period":"2022 - Present",'
    '"evidence":"Backend Engineer at Example Corp (2022 - Present)"}]}'
)


class FakeProvider:
    """Provider that replays queued strings or exceptions in order."""

    model = "fake-model"

    def __init__(self, responses: Sequence[str | BaseException]) -> None:
        self.responses = list(responses)
        self.stats = LLMStats()
        self.calls: list[dict] = []

    def complete(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        response_format: dict | None = None,
        temperature: float = 0.0,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        self.calls.append(
            {
                "messages": list(messages),
                "response_format": response_format,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
        )
        self.stats.requests += 1
        if not self.responses:
            raise AssertionError("FakeProvider ran out of queued responses")

        item = self.responses.pop(0)
        if isinstance(item, BaseException):
            self.stats.failures += 1
            raise item

        self.stats.successes += 1
        self.stats.record_tokens(10, 5, 15)
        return LLMResponse(
            content=item,
            prompt_tokens=10,
            completion_tokens=5,
            total_tokens=15,
        )
