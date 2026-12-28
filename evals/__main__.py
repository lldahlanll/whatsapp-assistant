"""Jalankan eval dengan LLM asli: ``python -m evals``. Lihat evals/README.md."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import time
from collections import Counter, defaultdict
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import structlog
from dotenv import dotenv_values

from evals.case import Case, grade
from evals.cases import CASES
from evals.world import Sessions, World
from tests.pg import create_database, drop_database
from whatsapp_platform.infrastructure.ai.ai_service import AIService
from whatsapp_platform.infrastructure.ai.intent_classifier import LLMIntentClassifier
from whatsapp_platform.infrastructure.ai.interfaces import AllProvidersExhaustedError
from whatsapp_platform.infrastructure.ai.key_pool import KeyPool
from whatsapp_platform.infrastructure.ai.provider_strategy import FixedPriorityStrategy
from whatsapp_platform.infrastructure.ai.providers.ninerouter import NineRouterProvider
from whatsapp_platform.infrastructure.config.settings import Settings
from whatsapp_platform.infrastructure.database.base import Base, create_engine_and_session_factory
from whatsapp_platform.shared.utils.timezone import now_local

RESULTS = Path(__file__).parent / "results"
_calls: ContextVar[list[dict[str, Any]] | None] = ContextVar("eval_llm_calls", default=None)


async def _record_llm_call(response: httpx.Response) -> None:
    """Catat model yang benar-benar menjawab: 9router bisa berpindah model diam-diam."""
    await response.aread()
    calls = _calls.get()
    if calls is None:
        return
    try:
        body = response.json()
    except ValueError:
        body = {}
    calls.append({
        "status": response.status_code,
        "model": body.get("model"),
        "tokens": (body.get("usage") or {}).get("total_tokens", 0),
    })


async def _run_case(case: Case, number: int, sessions: Sessions, ai: AIService, settings: Settings) -> dict[str, Any]:
    world = World(sessions, case, number)
    await world.seed()
    before = await world.state()
    calls: list[dict[str, Any]] = []
    _calls.set(calls)
    use_case = world.use_case(ai, LLMIntentClassifier(ai, timeout_seconds=30), settings)
    talk: list[str] = []
    today, start = now_local().date(), time.monotonic()
    error = None
    try:
        for body in case.say:
            talk += [f"user: {body}", f"bot: {await world.say(use_case, body)}"]
    except AllProvidersExhaustedError as exc:
        error = str(exc)
    reply = talk[-1].removeprefix("bot: ") if talk else ""
    problems = [] if error else grade(case, before, await world.state(), world.executor.succeeded, reply, today)
    return {
        "id": case.id, "status": "error" if error else "fail" if problems else "pass", "problems": problems,
        "error": error, "talk": talk, "tools": world.executor.calls, "llm": calls,
        "seconds": round(time.monotonic() - start, 1),
    }


async def run(cases: list[Case], env_file: Path, base_url: str, jobs: int, pause: float) -> list[dict[str, Any]]:
    # Hanya nilai NINEROUTER_* yang dibaca; DATABASE_URL produksi di file yang sama sengaja diabaikan.
    env = {k: v for k, v in dotenv_values(env_file).items() if k.startswith("NINEROUTER_") and v}
    if not env.get("NINEROUTER_API_KEYS"):
        raise SystemExit(f"NINEROUTER_API_KEYS tidak ada di {env_file}")
    settings = Settings(_env_file=None, ai_memory_enabled=True, scheduler_enabled=True)  # type: ignore[call-arg]
    chat, tools = env.get("NINEROUTER_MODEL_CHAT", "chat-pool"), env.get("NINEROUTER_MODEL_TOOLS", "tools-pool")
    vision = env.get("NINEROUTER_MODEL_VISION", "vision-pool")
    keys = [k.strip() for k in env["NINEROUTER_API_KEYS"].split(",") if k.strip()]

    url = await create_database()
    engine, sessions = create_engine_and_session_factory(url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    gate, results = asyncio.Semaphore(jobs), []

    async with httpx.AsyncClient(timeout=60, event_hooks={"response": [_record_llm_call]}) as client:

        async def one(number: int, case: Case) -> None:
            async with gate:
                for attempt in range(2):
                    # AIService baru: cooldown akibat satu kasus tidak menjatuhkan kasus lain.
                    ai = AIService(
                        providers={"ninerouter": (NineRouterProvider(client, base_url), KeyPool(keys))},
                        strategy=FixedPriorityStrategy(["ninerouter"]),
                        default_models={"ninerouter": chat},
                        intent_models={"ninerouter": {"finance": tools, "memory": tools, "image": vision}},
                    )
                    result = await _run_case(case, number * 10 + attempt, sessions, ai, settings)
                    if result["status"] != "error":
                        break
                    await asyncio.sleep(20)
                results.append(result)
                print({"pass": ".", "fail": "F", "error": "E"}[result["status"]], end="", flush=True)
                await asyncio.sleep(pause)

        try:
            await asyncio.gather(*(one(i, c) for i, c in enumerate(cases, 1)))
        finally:
            await engine.dispose()
            await drop_database(url)
    print()
    order = {c.id: i for i, c in enumerate(cases)}
    return sorted(results, key=lambda r: order[r["id"]])


def report(results: list[dict[str, Any]], previous: dict[str, str] | None) -> None:
    groups: dict[str, Counter[str]] = defaultdict(Counter)
    models: Counter[str] = Counter()
    for r in results:
        groups[r["id"].split("/")[0]][r["status"]] += 1
        models.update(f"{c['model']} ({c['status']})" for c in r["llm"])
        if r["status"] != "pass":
            print(f"\n{r['status'].upper()} {r['id']}")
            for line in [*r["talk"], *(f"  tool: {c}" for c in r["tools"]), *(f"  !! {p}" for p in r["problems"])]:
                print("  " + line.replace("\n", "\n       "))
            if r["error"]:
                print(f"    !! {r['error']}")
    print("\nKelompok      lulus")
    for name, c in groups.items():
        print(f"{name:<12} {c['pass']:>3}/{c.total() - c['error']}" + (f"  (error {c['error']})" if c["error"] else ""))
    total = Counter(r["status"] for r in results)
    judged = total["pass"] + total["fail"]
    print(f"{'TOTAL':<12} {total['pass']:>3}/{judged}  = {total['pass'] / max(judged, 1):.0%}; error {total['error']}")
    print(f"token: {sum(c['tokens'] or 0 for r in results for c in r['llm']):,}; model: {dict(models)}")
    if previous:
        now = {r["id"]: r["status"] for r in results}
        for label, want in (("Baru rusak", ("pass", "fail")), ("Baru benar", ("fail", "pass"))):
            ids = [i for i, s in now.items() if (previous.get(i), s) == want]
            print(f"{label}: {', '.join(ids) or '-'}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m evals", description=__doc__)
    parser.add_argument("filter", nargs="*", help="awalan id kasus, mis. hapus atau keluar/kopi (kosong = semua)")
    parser.add_argument("--env-file", type=Path, required=True, help="file berisi NINEROUTER_*, mis. .env.docker bot")
    parser.add_argument("--base-url", default="http://127.0.0.1:20128/v1")
    parser.add_argument("--jobs", type=int, default=2, help="kasus bersamaan (kuota LLM dipakai bersama bot live)")
    parser.add_argument("--pause", type=float, default=1.0, help="jeda detik setelah tiap kasus")
    parser.add_argument("--compare", type=Path, help="hasil lama (JSON) untuk dibandingkan")
    args = parser.parse_args()

    structlog.configure(wrapper_class=structlog.make_filtering_bound_logger(logging.CRITICAL))
    cases = [c for c in CASES if not args.filter or any(c.id.startswith(f) for f in args.filter)]
    if not cases:
        raise SystemExit("Tidak ada kasus yang cocok.")
    previous = {r["id"]: r["status"] for r in json.loads(args.compare.read_text())} if args.compare else None
    results = asyncio.run(run(cases, args.env_file, args.base_url, args.jobs, args.pause))
    report(results, previous)
    RESULTS.mkdir(exist_ok=True)
    out = RESULTS / f"{datetime.now():%Y%m%d-%H%M%S}.json"
    out.write_text(json.dumps(results, ensure_ascii=False, indent=1))
    print(f"Hasil lengkap: {out}")


if __name__ == "__main__":
    main()
