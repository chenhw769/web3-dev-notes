#!/usr/bin/env python3
"""Minimal offline reproduction for x402-foundation/x402 PR #4973 (Refs #4917).

Demonstrates why calling `fastapi_payment_middleware(routes, server)(request, call_next)`
inside an `@app.middleware("http")` wrapper triggers synchronous facilitator
`GET /supported` initialization on EVERY incoming request—including free
`GET /health` checks—even though HTTP status codes match expectations
(`[200, 200, 200, 402]`).

Compares three single-app, single-facilitator scenarios across:
  3x `GET /health` (free route) + 1x unpaid `GET /api/weather/Paris` (protected route)

  1. Per-request factory wrapper (baseline `b8fa6bdb`)  -> `/supported` counts: `[0, 1, 2, 3, 4]`
  2. Register once at app build (`7cb3fb71`)            -> `/supported` counts: `[1, 1, 1, 1, 1]`
  3. Register once + initial `503`, next retry succeeds -> `/supported` counts: `[1, 1, 1, 1, 2]`

Also documents the standalone FastAPI route-handler parameter annotation fix in
`docs/schemes/batch-settlement.mdx` (`async def weather(response)` -> `422` vs
`async def weather(response: Response)` -> `200` when invoked directly; unpaid
requests through `payment_middleware` still return `402` first).

Runs with the Python 3.10+ standard library alone (zero third-party packages,
no network sockets, no wallet or RPC). If `x402[fastapi,evm]` and its HTTP
transport dependencies are installed in the active interpreter, it also
cross-checks all three sequences and the standalone `422 -> 200` handler
injection behavior against the live `x402` SDK and FastAPI `TestClient`.
"""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

NETWORK_BASE_SEPOLIA = "eip155:84532"
USDC_BASE_SEPOLIA = "0x036CbD53842c5426634e7929541eC2318f3dCF7e"
PAY_TO_PLACEHOLDER = "0x1111111111111111111111111111111111111111"
PRICE_USD = "$0.01"
ATOMIC_USDC_AMOUNT = "10000"  # 0.01 USDC (6 decimals on Base Sepolia)


@dataclass(frozen=True)
class SimRequest:
    method: str
    path: str
    headers: dict[str, str]


@dataclass(frozen=True)
class SimResponse:
    status_code: int
    body: dict[str, object]
    headers: dict[str, str]


@dataclass(frozen=True)
class ScenarioResult:
    label: str
    statuses: list[int]
    supported_counts: list[int]
    paid_handler_runs: int
    offer_amount: str
    offer_network: str
    offer_asset: str


Handler = Callable[[SimRequest], Awaitable[SimResponse]]
Middleware = Callable[[SimRequest, Handler], Awaitable[SimResponse]]


class MockFacilitator:
    """Offline model of HTTPFacilitatorClient (`GET /supported`)."""

    def __init__(self, *, fail_first_with_503: bool = False) -> None:
        self.fail_first_with_503 = fail_first_with_503
        self.calls = 0

    def get_supported(self) -> dict[str, object]:
        self.calls += 1
        if self.fail_first_with_503 and self.calls == 1:
            raise ValueError("Facilitator get_supported failed (503): transient test error")
        return {
            "kinds": [{"x402Version": 2, "scheme": "exact", "network": NETWORK_BASE_SEPOLIA}],
            "extensions": [],
            "signers": {},
        }


def make_payment_required_header() -> str:
    payload = {
        "x402Version": 2,
        "accepts": [
            {
                "scheme": "exact",
                "network": NETWORK_BASE_SEPOLIA,
                "amount": ATOMIC_USDC_AMOUNT,
                "asset": USDC_BASE_SEPOLIA,
                "payTo": PAY_TO_PLACEHOLDER,
                "maxTimeoutSeconds": 300,
                "extra": {"name": "USDC", "version": "2"},
            }
        ],
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return base64.b64encode(raw).decode("ascii")


def model_payment_middleware(
    protected_prefix: str,
    facilitator: MockFacilitator,
    *,
    scheme_registered: bool = True,
    sync_facilitator_on_start: bool = True,
) -> Middleware:
    """Mirrors `x402.http.middleware.fastapi.payment_middleware` (`fastapi.py:195-510`)."""
    init_done = False

    def initialize() -> None:
        facilitator.get_supported()
        if not scheme_registered:
            # Mirrors `RouteConfigurationError` -> `is_fatal_startup_init_error` (`background_init.py:16-41`)
            raise SystemExit(
                f'RouteConfigurationError: No scheme implementation registered for "exact" on network "{NETWORK_BASE_SEPOLIA}"'
            )

    if sync_facilitator_on_start:
        try:
            initialize()
            init_done = True
        except ValueError:
            # Transient HTTP/network failure: `handle_background_init_error` logs a warning and keeps `init_done = False`
            pass

    async def middleware(request: SimRequest, call_next: Handler) -> SimResponse:
        nonlocal init_done

        requires_payment = request.method == "GET" and request.path.startswith(protected_prefix)
        if not requires_payment:
            return await call_next(request)

        if sync_facilitator_on_start and not init_done:
            await asyncio.to_thread(initialize)
            init_done = True

        payment_header = request.headers.get("payment-signature") or request.headers.get("x-payment")
        if not payment_header:
            return SimResponse(
                status_code=402,
                body={},
                headers={"PAYMENT-REQUIRED": make_payment_required_header()},
            )
        return await call_next(request)

    return middleware


async def run_stdlib_scenario(
    label: str,
    *,
    per_request_factory: bool,
    fail_first_with_503: bool = False,
) -> ScenarioResult:
    facilitator = MockFacilitator(fail_first_with_503=fail_first_with_503)
    paid_handler_runs = 0

    async def route_dispatch(request: SimRequest) -> SimResponse:
        nonlocal paid_handler_runs
        if request.path == "/health":
            return SimResponse(200, {"status": "ok"}, {})
        if request.path.startswith("/api/weather/"):
            paid_handler_runs += 1
            return SimResponse(200, {"weather": "sunny"}, {})
        return SimResponse(404, {"error": "not found"}, {})

    if per_request_factory:
        async def app_entry(request: SimRequest) -> SimResponse:
            # Old pattern (`b8fa6bdb`): 1st call invokes the factory on EVERY request;
            # 2nd call creates the handler coroutine and checks `requires_payment(context)` when awaited.
            return await model_payment_middleware("/api/weather/", facilitator)(
                request, route_dispatch
            )
    else:
        # Fixed pattern (`7cb3fb71`): build middleware once when constructing the app.
        registered_mw = model_payment_middleware("/api/weather/", facilitator)

        async def app_entry(request: SimRequest) -> SimResponse:
            return await registered_mw(request, route_dispatch)

    counts = [facilitator.calls]  # Count right after app setup
    statuses: list[int] = []
    requests = [
        SimRequest("GET", "/health", {}),
        SimRequest("GET", "/health", {}),
        SimRequest("GET", "/health", {}),
        SimRequest("GET", "/api/weather/Paris", {"Accept": "application/json"}),
    ]

    last_resp: SimResponse | None = None
    for req in requests:
        last_resp = await app_entry(req)
        statuses.append(last_resp.status_code)
        counts.append(facilitator.calls)

    if last_resp is None or last_resp.status_code != 402:
        raise RuntimeError(f"Expected final 402 response, got {last_resp}")
    decoded = json.loads(base64.b64decode(last_resp.headers["PAYMENT-REQUIRED"], validate=True))
    offer = decoded["accepts"][0]
    return ScenarioResult(
        label=label,
        statuses=statuses,
        supported_counts=counts,
        paid_handler_runs=paid_handler_runs,
        offer_amount=str(offer["amount"]),
        offer_network=str(offer["network"]),
        offer_asset=str(offer["asset"]),
    )


def _check_equal(actual: object, expected: object, context: str) -> None:
    """Explicit runtime check that remains active even under `python -O`."""
    if actual != expected:
        raise RuntimeError(f"{context}: expected {expected!r}, got {actual!r}")


def try_live_x402_crosscheck() -> tuple[str, bool]:
    """If `x402[fastapi,evm]` and HTTP dependencies are installed, cross-check against the live SDK."""
    try:
        import contextlib
        import io
        from unittest.mock import patch

        import httpcore  # type: ignore[import-not-found]  # noqa: F401
        import httpx  # type: ignore[import-not-found]
        from fastapi import FastAPI, Response  # type: ignore[import-not-found]
        from fastapi.testclient import TestClient  # type: ignore[import-not-found]
        from x402 import x402ResourceServer  # type: ignore[import-not-found]
        from x402.http import HTTPFacilitatorClient  # type: ignore[import-not-found]
        from x402.http.middleware import fastapi_payment_middleware  # type: ignore[import-not-found]
        from x402.http.middleware.fastapi import set_settlement_overrides  # type: ignore[import-not-found]
        from x402.mechanisms.evm.exact import ExactEvmServerScheme  # type: ignore[import-not-found]
    except ImportError as exc:
        missing_mod = exc.name or "dependency"
        return (
            f"stdlib-only (missing `{missing_mod}`; install `x402[fastapi,evm]` for live SDK cross-check)",
            False,
        )

    routes = {
        "GET /api/weather/*": {
            "accepts": {
                "scheme": "exact",
                "payTo": PAY_TO_PLACEHOLDER,
                "price": PRICE_USD,
                "network": NETWORK_BASE_SEPOLIA,
            }
        }
    }
    kind = {"x402Version": 2, "network": NETWORK_BASE_SEPOLIA, "scheme": "exact"}

    def run_live(per_request: bool, fail_first: bool) -> tuple[list[int], list[int], str]:
        calls: list[tuple[str, str]] = []
        paid_runs = 0
        buf = io.StringIO()

        def respond(request: httpx.Request) -> httpx.Response:
            calls.append((request.method, request.url.path))
            if fail_first and len(calls) == 1:
                return httpx.Response(503, text="transient test error")
            return httpx.Response(200, json={"kinds": [kind], "extensions": [], "signers": {}})

        with (
            contextlib.redirect_stdout(buf),
            patch.object(
                httpx.HTTPTransport,
                "handle_request",
                httpx.MockTransport(respond).handle_request,
            ),
        ):
            app = FastAPI()
            facilitator = HTTPFacilitatorClient()
            server = x402ResourceServer(facilitator)
            server.register("eip155:*", ExactEvmServerScheme())

            if per_request:
                @app.middleware("http")
                async def x402_mw(request, call_next):  # type: ignore[no-untyped-def]
                    return await fastapi_payment_middleware(routes, server)(request, call_next)
            else:
                app.middleware("http")(fastapi_payment_middleware(routes, server))

            counts = [len(calls)]

            @app.get("/health")
            async def health() -> dict[str, str]:
                return {"status": "ok"}

            @app.get("/api/weather/{city}")
            async def weather(city: str) -> dict[str, str]:
                nonlocal paid_runs
                paid_runs += 1
                return {"city": city}

            statuses: list[int] = []
            with TestClient(app) as client:
                for _ in range(3):
                    r = client.get("/health")
                    statuses.append(r.status_code)
                    counts.append(len(calls))
                r402 = client.get("/api/weather/Paris", headers={"Accept": "application/json"})
                statuses.append(r402.status_code)
                counts.append(len(calls))
                header = json.loads(
                    base64.b64decode(r402.headers["PAYMENT-REQUIRED"], validate=True)
                )
                offer = header["accepts"][0]
                _check_equal(str(offer["amount"]), ATOMIC_USDC_AMOUNT, "live 402 offer amount")
                _check_equal(str(offer["network"]), NETWORK_BASE_SEPOLIA, "live 402 offer network")
                _check_equal(
                    str(offer["asset"]).lower(),
                    USDC_BASE_SEPOLIA.lower(),
                    "live 402 offer asset",
                )
            _check_equal(paid_runs, 0, "live paid handler runs on unpaid request")
            _check_equal(
                calls,
                [("GET", "/facilitator/supported")] * len(calls),
                "live facilitator request method/path",
            )
            return statuses, counts, buf.getvalue()

    s_old, c_old, _ = run_live(per_request=True, fail_first=False)
    _check_equal((s_old, c_old), ([200, 200, 200, 402], [0, 1, 2, 3, 4]), "live per-request factory")

    s_new, c_new, _ = run_live(per_request=False, fail_first=False)
    _check_equal((s_new, c_new), ([200, 200, 200, 402], [1, 1, 1, 1, 1]), "live one-time registration")

    s_503, c_503, out_503 = run_live(per_request=False, fail_first=True)
    _check_equal((s_503, c_503), ([200, 200, 200, 402], [1, 1, 1, 1, 2]), "live transient 503 retry")
    if "Warning: failed to initialize x402 server" not in out_503:
        raise RuntimeError(f"Expected startup warning on initial 503, got {out_503!r}")

    # Verify the standalone FastAPI handler annotation fix (`422` without `: Response` -> `200` with `: Response`)
    demo_app = FastAPI()

    async def weather_unannotated(response):  # type: ignore[no-untyped-def]
        set_settlement_overrides(response, {"amount": "50%"})
        return {"report": {"weather": "sunny", "temperature": 70}}

    async def weather_annotated(response):  # type: ignore[no-untyped-def]
        set_settlement_overrides(response, {"amount": "50%"})
        return {"report": {"weather": "sunny", "temperature": 70}}

    weather_annotated.__annotations__ = {"response": Response}
    demo_app.get("/unannotated")(weather_unannotated)
    demo_app.get("/annotated")(weather_annotated)

    with TestClient(demo_app) as client:
        _check_equal(client.get("/unannotated").status_code, 422, "standalone unannotated handler")
        _check_equal(client.get("/annotated").status_code, 200, "standalone Response-annotated handler")

    return (
        "verified against live x402 + FastAPI TestClient (including standalone 422 -> 200 Response injection)",
        True,
    )


async def _run_all() -> list[ScenarioResult]:
    return [
        await run_stdlib_scenario(
            "1. Per-request factory (base b8fa6bdb)",
            per_request_factory=True,
        ),
        await run_stdlib_scenario(
            "2. Register once at setup (PR #4973 7cb3fb71)",
            per_request_factory=False,
        ),
        await run_stdlib_scenario(
            "3. Register once + initial 503, retry ok",
            per_request_factory=False,
            fail_first_with_503=True,
        ),
    ]


def main() -> None:
    results = asyncio.run(_run_all())
    expected_counts = [[0, 1, 2, 3, 4], [1, 1, 1, 1, 1], [1, 1, 1, 1, 2]]
    for res, exp in zip(results, expected_counts, strict=True):
        _check_equal(res.statuses, [200, 200, 200, 402], f"HTTP statuses for {res.label}")
        _check_equal(res.supported_counts, exp, f"/supported counts for {res.label}")
        _check_equal(res.paid_handler_runs, 0, f"paid handler runs for {res.label}")
        _check_equal(res.offer_amount, ATOMIC_USDC_AMOUNT, f"offer amount for {res.label}")
        _check_equal(res.offer_network, NETWORK_BASE_SEPOLIA, f"offer network for {res.label}")
        _check_equal(res.offer_asset.lower(), USDC_BASE_SEPOLIA.lower(), f"offer asset for {res.label}")

    engine_note, ran_live_fastapi = try_live_x402_crosscheck()
    print(f"Engine check : {engine_note}")
    print("Traffic trace: [after_setup, free_1, free_2, free_3, unpaid_weather]")
    print(
        f"402 offer    : {ATOMIC_USDC_AMOUNT} atomic units ({PRICE_USD} USDC on {NETWORK_BASE_SEPOLIA}, paid handler runs = 0)\n"
    )

    header = (
        f"{'Registration pattern':<45} | {'HTTP statuses':<20} | "
        f"{'Cumulative GET /supported':<25} | {'Total lookups'}"
    )
    print(header)
    print("-" * len(header))
    for res in results:
        total = res.supported_counts[-1]
        unit = "call" if total == 1 else "calls"
        print(
            f"{res.label:<45} | {str(res.statuses):<20} | "
            f"{str(res.supported_counts):<25} | {total} {unit}"
        )

    handler_mode = "verified via FastAPI TestClient" if ran_live_fastapi else "doc note; install FastAPI to execute live"
    print(f"\nStandalone FastAPI handler injection ({handler_mode}, docs/schemes/batch-settlement.mdx):")
    print("  `async def weather(response):`           -> 422 when mounted directly (treated as required query param)")
    print("  `async def weather(response: Response):` -> 200 when mounted directly (unpaid middleware calls still return 402)")


if __name__ == "__main__":
    main()
