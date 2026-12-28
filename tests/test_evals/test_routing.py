"""Lapis eval tanpa LLM: router harus menawarkan tool yang benar pada pesan pertama setiap kasus."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from evals.cases import CASES, ROUTER_GAPS
from evals.world import World
from whatsapp_platform.infrastructure.ai.interfaces import AIResponse
from whatsapp_platform.infrastructure.config.settings import Settings

ROUTED = [
    pytest.param(c, id=c.id, marks=pytest.mark.xfail(strict=True, reason="celah router") if c.id in ROUTER_GAPS else ())
    for c in CASES
    if c.offer
]


def test_case_ids_are_unique_and_gaps_exist() -> None:
    ids = [c.id for c in CASES]
    assert len(set(ids)) == len(ids)
    assert ROUTER_GAPS <= {c.id for c in CASES if c.offer}


@pytest.mark.parametrize("case", ROUTED)
async def test_router_offers_the_needed_tool(case) -> None:
    response = AIResponse(text="ok", provider_used="x", key_index_used=0, token_usage=None, latency_ms=1.0)
    ai = SimpleNamespace(
        generate_reply=AsyncMock(return_value=response),
        generate_reply_with_tools=AsyncMock(return_value=response),
        append_to_context=AsyncMock(),
    )
    world = World(sessions=None, case=case, number=1)  # type: ignore[arg-type]
    # classify → None: tanpa classifier, keputusan murni milik router kata kunci.
    use_case = world.use_case(ai, AsyncMock(classify=AsyncMock(return_value=None)), Settings(_env_file=None))
    await world.say(use_case, case.say[0])
    offered = ai.generate_reply_with_tools.call_args
    assert case.offer in ({t.name for t in offered.kwargs["tools"]} if offered else set())
