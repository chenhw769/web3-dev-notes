# Two pairs of parentheses, four facilitator calls: FastAPI middleware setup in `x402`

Send three free health checks and one unpaid weather request to a single FastAPI app protected by `x402`:

- `GET /health` × 3 (unprotected health check)
- `GET /api/weather/Paris` × 1 (protected `$0.01` USDC route on Base Sepolia `eip155:84532`, sent without a payment header)

Both registration patterns below return the exact same HTTP status codes (`[200, 200, 200, 402]`) and the exact same `PAYMENT-REQUIRED` header (`10000` atomic USDC units). Yet wrapping `fastapi_payment_middleware(routes, server)(request, call_next)` inside `@app.middleware("http")` invokes the middleware factory on **every single HTTP request**—triggering `4` synchronous facilitator `GET /supported` lookups instead of `1`, including `3` lookups on free `/health` checks.

[x402-foundation/x402 PR #4973](https://github.com/x402-foundation/x402/pull/4973) (**Open**, submitted `2026-12-30`, updated `2026-12-31` at [`7cb3fb71`](https://github.com/x402-foundation/x402/commit/7cb3fb71257fdb6729ed8e6aa68233f8ddf5ff70), `Refs #4917`) updates four FastAPI and batch-settlement documentation/example files to register the returned async middleware function once when building the app, completes the EVM scheme setup and dependency notes, and annotates `response: Response` in the batch-settlement Python documentation snippet.

## Quick run (zero dependencies)

Run [repro.py](./repro.py) with Python 3.10+. No third-party packages, network sockets, wallet, or RPC endpoint are required. If `x402[fastapi,evm]` and its HTTP transport dependencies are installed in the active environment, the script also cross-checks all three cumulative `/supported` sequences and the standalone `422 -> 200` FastAPI `Response` injection fix against the live `x402` SDK and `TestClient`.

```sh
python3 repro.py
```

| Single-app, single-facilitator scenario (`sync_facilitator_on_start=True`) | HTTP statuses | Cumulative `GET /supported` (`[setup, free1, free2, free3, unpaid]`) | Total `/supported` calls |
| :--- | :--- | :--- | :--- |
| Per-request factory inside `@app.middleware("http")` (baseline [`b8fa6bdb`](https://github.com/x402-foundation/x402/blob/b8fa6bdbdc8ccca63cad0d6c33305551dce9cbae/python/x402/http/middleware/README.md#L41-L44)) | `200, 200, 200, 402` | `[0, 1, 2, 3, 4]` | **`4` calls** (`3` on `/health`) |
| Register once via `app.middleware("http")(fastapi_payment_middleware(routes, server))` ([`7cb3fb71`](https://github.com/x402-foundation/x402/blob/7cb3fb71257fdb6729ed8e6aa68233f8ddf5ff70/python/x402/http/middleware/README.md#L43-L44)) | `200, 200, 200, 402` | `[1, 1, 1, 1, 1]` | **`1` call** (at app setup) |
| Register once + initial `/supported` returns transient `503`, next retry succeeds | `200, 200, 200, 402` | `[1, 1, 1, 1, 2]` | **`2` calls** (`/health` does not retry) |

## Why `requires_payment(context)` did not stop the `/supported` lookup

Look at the two pairs of parentheses in the original wrapper:

```python
@app.middleware("http")
async def x402_middleware(request, call_next):
    return await fastapi_payment_middleware(routes, server)(request, call_next)
```

1. **First pair `(routes, server)` — factory execution ([`fastapi.py:195-270`](https://github.com/x402-foundation/x402/blob/7cb3fb71257fdb6729ed8e6aa68233f8ddf5ff70/python/x402/http/middleware/fastapi.py#L195-L270)):** `fastapi_payment_middleware` (a lazy export in [`python/x402/http/middleware/__init__.py:46-47`](https://github.com/x402-foundation/x402/blob/7cb3fb71257fdb6729ed8e6aa68233f8ddf5ff70/python/x402/http/middleware/__init__.py#L46-L47) aliasing `payment_middleware`) allocates a fresh `x402HTTPResourceServer(server, routes)` and a fresh local `init_done = False`. With `sync_facilitator_on_start=True` (the default), it immediately calls `http_server.initialize()` → [`x402ResourceServer.initialize()`](https://github.com/x402-foundation/x402/blob/7cb3fb71257fdb6729ed8e6aa68233f8ddf5ff70/python/x402/server_base.py#L610-L614) → [`HTTPFacilitatorClient.get_supported()`](https://github.com/x402-foundation/x402/blob/7cb3fb71257fdb6729ed8e6aa68233f8ddf5ff70/python/x402/http/facilitator_client.py#L277-L303). Because `x402ResourceServer.initialize()` does not short-circuit on previously populated maps and `get_supported()` uses a **synchronous** `httpx.Client` designed for startup, calling the factory inside `async def x402_middleware` performs a synchronous blocking HTTP `GET /supported` on FastAPI's event loop on every incoming request.
2. **Second pair `(request, call_next)` — request handler ([`fastapi.py:276-312`](https://github.com/x402-foundation/x402/blob/7cb3fb71257fdb6729ed8e6aa68233f8ddf5ff70/python/x402/http/middleware/fastapi.py#L276-L312)):** Calling the returned `async def middleware(request, call_next)` creates a coroutine; awaiting it checks `http_server.requires_payment(context)` at line `298`. Free routes like `GET /health` skip payment verification, but the `/supported` lookup in the first call has already happened.

Registering the returned async middleware function during app construction—`app.middleware("http")(fastapi_payment_middleware(routes, server))`—matches FastAPI's middleware decorator API: `payment_middleware` runs once during app construction, and every request then reuses the same closure (`http_server` and `init_done`).

## Startup failure boundaries and review improvements (`7cb3fb71`)

- **Transient `503` / network error vs. fatal startup misconfiguration ([`background_init.py:16-41`](https://github.com/x402-foundation/x402/blob/7cb3fb71257fdb6729ed8e6aa68233f8ddf5ff70/python/x402/http/background_init.py#L16-L41)):** During startup initialization, `handle_background_init_error` distinguishes retryable network/HTTP failures from permanent configuration mismatches. After an initial `503` or connection failure, it prints a warning and leaves `init_done = False` without exiting: free `/health` requests still return `200` without triggering a retry, while protected requests retry `http_server.initialize` in a worker thread via `asyncio.to_thread` ([`fastapi.py:271-312`](https://github.com/x402-foundation/x402/blob/7cb3fb71257fdb6729ed8e6aa68233f8ddf5ff70/python/x402/http/middleware/fastapi.py#L271-L312)). In our single-blip simulation, the first protected request's retry succeeds and returns `402` (`2` total lookups). By contrast, startup `FacilitatorCapabilityError` and `RouteConfigurationError` terminate the process via `_process_exit(1)`.
- **Docstring EVM scheme & extras ([`README.md:13-44`](https://github.com/x402-foundation/x402/blob/7cb3fb71257fdb6729ed8e6aa68233f8ddf5ff70/python/x402/http/middleware/README.md#L13-L44), [`fastapi.py:214-245`](https://github.com/x402-foundation/x402/blob/7cb3fb71257fdb6729ed8e6aa68233f8ddf5ff70/python/x402/http/middleware/fastapi.py#L214-L245)):** Two separate issues affected standalone execution: installing only `x402[fastapi]` fails on `ExactEvmServerScheme` import (`ModuleNotFoundError: No module named 'eth_abi'`), while leaving `# ... register schemes ...` unfilled in the old per-request docstring triggered `RouteConfigurationError` on the first incoming request (or at app construction if moved to one-time setup without registering the scheme). Both examples now document `x402[fastapi,evm]` and register `ExactEvmServerScheme()`.
- **Batch-settlement examples & FastAPI `Response` injection ([`examples/python/servers/batch-settlement/main.py:157`](https://github.com/x402-foundation/x402/blob/7cb3fb71257fdb6729ed8e6aa68233f8ddf5ff70/examples/python/servers/batch-settlement/main.py#L157), [`docs/schemes/batch-settlement.mdx:114-167`](https://github.com/x402-foundation/x402/blob/7cb3fb71257fdb6729ed8e6aa68233f8ddf5ff70/docs/schemes/batch-settlement.mdx#L114-L167)):** Following review feedback ([`discussion_r5096998154`](https://github.com/x402-foundation/x402/pull/4973#discussion_r5096998154)), commit [`7cb3fb71`](https://github.com/x402-foundation/x402/commit/7cb3fb71257fdb6729ed8e6aa68233f8ddf5ff70) applied the same one-time registration to both batch-settlement Python examples so off-chain voucher requests no longer re-fetch `/supported`. In `docs/schemes/batch-settlement.mdx`, it also annotated `async def weather(response: Response):`—when testing that route handler directly without `: Response`, FastAPI treats `response` as a required query parameter (`422 Unprocessable Entity` when omitted) instead of injecting the Starlette `Response` object required by [`set_settlement_overrides`](https://github.com/x402-foundation/x402/blob/7cb3fb71257fdb6729ed8e6aa68233f8ddf5ff70/python/x402/http/middleware/fastapi.py#L513-L526) (unpaid requests through `payment_middleware` still return `402` before reaching the handler).

## Running the upstream `x402` unit tests

In an `x402-foundation/x402` checkout at [`7cb3fb71257fdb6729ed8e6aa68233f8ddf5ff70`](https://github.com/x402-foundation/x402/commit/7cb3fb71257fdb6729ed8e6aa68233f8ddf5ff70) inside `python/x402`:

```sh
uv run --locked pytest -q \
  tests/unit/http/middleware/test_fastapi.py \
  tests/unit/http/test_background_init.py
```

## Provenance and scope

- **Upstream status & contribution type:** [x402-foundation/x402#4973](https://github.com/x402-foundation/x402/pull/4973) by `chenhw769` is **Open** (Ready for review as of `2027-01-02`, unmerged; `Refs #4917`, [second comment item](https://github.com/x402-foundation/x402/issues/4917#issuecomment-8095148903)). It is a **documentation and example fix only** across 4 files (`+15 / −16`); no SDK runtime code changed and no new repository tests were added.
- **Scope of the `4 -> 1` count:** Each independently constructed middleware instance runs default synchronous initialization once. The `4 -> 1` comparison applies to a single FastAPI application instance with a single facilitator, default `sync_facilitator_on_start=True`, and successful initial setup; in multi-worker deployments, worker counts depend on how the application is loaded (for example, per-worker app construction vs. preloaded forking).
- **Verified locally:** CPython `3.13.16`, `x402 2.32.0`, `FastAPI 0.162.0`, `Starlette 1.3.1`, `HTTPX 0.28.1`; 69 related unit tests (`test_fastapi.py` + `test_background_init.py`) re-verified on `7cb3fb71` (and `4,518 passed, 81 skipped` across the full Python test suite in Stage 1).
- **Not verified:** Live production facilitator endpoints, real EVM wallet signatures, on-chain RPC settlement, `/verify` or `/settle` execution, or external AI agent clients.
