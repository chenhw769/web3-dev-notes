# When an x402 Solana Server's RPC Refresh Fails: Stale `extra` Hints vs. Buyer Fallback

In `@x402/svm`, a seller server configured with `rpcUrl` can pre-embed optional transaction-construction hints in an HTTP `402 Payment Required` challenge (`extra.recentBlockhash` and `extra.lastValidBlockHeight` in `exact`, plus `extra.recentSlot` in `upto`) so buyers do not need an extra Solana RPC round trip. When those hints are absent, the buyer automatically queries its own RPC.

Before [x402-foundation/x402 PR #4988](https://github.com/x402-foundation/x402/pull/4988) (**Open**, Ready for review as of `2027-01-02`, `Refs #4578`), both TypeScript SVM server schemes shallow-copied incoming `extra` fields *before* calling `rpc.getLatestBlockhash().send()`, and left an empty `catch {}` block on error. When route or price `extra` already carried well-formed hints—or when facilitator `extra` supplied them in `upto`—a failed refresh returned a normal-looking HTTP `402` that still embedded the stale hints, silencing the buyer's fallback RPC calls.

## Quick run (zero dependencies)

Run [demo.mjs](./demo.mjs) with Node.js 20+. No `npm install`, wallet, or external Solana RPC is required. The script spins up a local `127.0.0.1` loopback JSON-RPC server and models the relevant `@x402/svm` `exact` and `upto` server hint branches and buyer fallback logic across the baseline and PR commits (for actual SDK execution and transaction construction, see [Running the upstream Vitest suite](#running-the-upstream-vitest-suite) below).

```sh
node demo.mjs
```

### Representative input & observed output

- **Prefilled route `extra` (frozen):** `memo: "invoice-42"`, `recentBlockhash: "EZ3rST5dvHmbanh75jc4PuLfV96vp9fEYBVeNk4FfM1k"` (valid 32-byte Base58), `lastValidBlockHeight: "12345"`
- **Prefilled facilitator `supportedKind.extra` (`upto`, frozen):** `feePayer: "EwWqGE4ZFKLofuestmU4LDdK7XM1N4ALgdZccwYugwGd"`, `recentSlot: "12345"`
- **Seller RPC (`rpcUrl` configured):** throws JSON-RPC `-32000 RPC unavailable` (the modeled payment challenge remains HTTP `402`; the JSON-RPC stub responds with HTTP `200` and error `-32000`)
- **Healthy buyer fallback RPC:** returns blockhash `"4vJ9JU1bJJE96FWSJKvHsmmFADCg4gpZQff4P3bkLKi"`, `lastValidBlockHeight: 67890`, finalized `slot: 98765`

| Server variant | `exact` buyer fallback RPCs | `exact` blockhash | `upto` buyer fallback RPCs | `upto` blockhash / `openSlot` |
| :--- | :--- | :--- | :--- | :--- |
| Baseline [`2756c9c`](https://github.com/x402-foundation/x402/commit/2756c9c340a3737a16a7ad3c1f0d7e702d73aa84) (empty `catch`) | `0` (skipped) | `EZ3rST5dvH…` *(stale)* | `0` (skipped) | `EZ3rST5dvH…` / **`12345`** *(stale)* |
| Commit 1 [`e569d97`](https://github.com/x402-foundation/x402/commit/e569d97f4b8ba81a1a0177ea31774b008fe4d8a3) (`exact` only) | `1` (`getLatestBlockhash`) | `4vJ9JU1bJJ…` *(fresh)* | `0` (skipped) | `EZ3rST5dvH…` / **`12345`** *(stale)* |
| Partial 2-key cleanup on `upto` | `1` (`getLatestBlockhash`) | `4vJ9JU1bJJ…` *(fresh)* | `1` (`getLatestBlockhash` only) | `4vJ9JU1bJJ…` / **`12345`** *(stale slot!)* |
| PR #4988 HEAD [`22d3472`](https://github.com/x402-foundation/x402/commit/22d347229ff7ae14c4fb535a1edfc057b51f4df0) | `1` (`getLatestBlockhash`) | `4vJ9JU1bJJ…` *(fresh)* | `2` (`getLatestBlockhash` + `getSlot`) | `4vJ9JU1bJJ…` / **`98765`** *(fresh)* |

*(Note: the `exact` client may fetch uncached mint metadata via `getAccountInfo`, and the `upto` client fetches mint metadata when its token-program hint is absent; the table above counts blockhash and slot fallback queries only.)*

## Why an empty `catch` silences client fallback

1. **Copy-and-merge happens before the RPC call:** The server schemes (`ExactSvmScheme` and `UptoSvmScheme`) do **not** cache fetched blockhashes across requests on their own. However, [`x402ResourceServer`](https://github.com/x402-foundation/x402/blob/22d347229ff7ae14c4fb535a1edfc057b51f4df0/typescript/packages/core/src/server/x402ResourceServer.ts#L880-L891) merges `price.extra` and `route.extra`, [`ExactSvmScheme.enhancePaymentRequirements`](https://github.com/x402-foundation/x402/blob/22d347229ff7ae14c4fb535a1edfc057b51f4df0/typescript/packages/mechanisms/svm/src/exact/server/scheme.ts#L141-L187) spreads `paymentRequirements.extra` into a new `extra` object, and [`UptoSvmScheme.enhancePaymentRequirements`](https://github.com/x402-foundation/x402/blob/22d347229ff7ae14c4fb535a1edfc057b51f4df0/typescript/packages/mechanisms/svm/src/upto/server/scheme.ts#L234-L264) spreads **both** `paymentRequirements.extra` and `supportedKind.extra` before calling `getLatestBlockhash().send()`.
2. **Clients validate syntax, not chain freshness:** Per the [server-side freshness guidance on #4598](https://github.com/x402-foundation/x402/pull/4598#issuecomment-7456024687) and the [SVM `exact` spec](https://github.com/x402-foundation/x402/blob/22d347229ff7ae14c4fb535a1edfc057b51f4df0/specs/schemes/exact/scheme_exact_svm.md#L78-L84), clients do not query current block height when a hint is present (otherwise every healthy payment would pay an extra RPC round trip). [`resolveBlockhash`](https://github.com/x402-foundation/x402/blob/22d347229ff7ae14c4fb535a1edfc057b51f4df0/typescript/packages/mechanisms/svm/src/utils.ts#L322-L351) accepts any string whose Base58-decoded length is `32` bytes—even if `lastValidBlockHeight` were deleted alone, `resolveBlockhash` defaults height to `0n` and still uses the stale `recentBlockhash`.
3. **`upto` resolves `recentSlot` independently:** [`UptoSvmScheme` on the client](https://github.com/x402-foundation/x402/blob/22d347229ff7ae14c4fb535a1edfc057b51f4df0/typescript/packages/mechanisms/svm/src/upto/client/scheme.ts#L76-L122) resolves the transaction blockhash separately from `openSlot` (via [`resolveOpenSlot`](https://github.com/x402-foundation/x402/blob/22d347229ff7ae14c4fb535a1edfc057b51f4df0/typescript/packages/mechanisms/svm/src/utils.ts#L366-L396)), which is one of the payment-channel PDA seeds. `UptoSvmScheme` on the server writes `extra.recentSlot = context.slot.toString()` (a decimal string accepted by `resolveOpenSlot` alongside `number`/`bigint`, whereas the [SVM `upto` spec](https://github.com/x402-foundation/x402/blob/22d347229ff7ae14c4fb535a1edfc057b51f4df0/specs/schemes/upto/scheme_upto_svm.md#L164-L166) documents `number` for `recentSlot` and `openSlot`). Deleting only the two blockhash keys on `upto` still leaves a stale `recentSlot` in place.
4. **Echo matching stays compatible:** `ExactSvmScheme` ([L42](https://github.com/x402-foundation/x402/blob/22d347229ff7ae14c4fb535a1edfc057b51f4df0/typescript/packages/mechanisms/svm/src/exact/server/scheme.ts#L42)) and `UptoSvmScheme` ([L60](https://github.com/x402-foundation/x402/blob/22d347229ff7ae14c4fb535a1edfc057b51f4df0/typescript/packages/mechanisms/svm/src/upto/server/scheme.ts#L60)) list these hint keys in `dynamicExtraFields`, so [`paymentRequirementsMatchAccepted`](https://github.com/x402-foundation/x402/blob/22d347229ff7ae14c4fb535a1edfc057b51f4df0/typescript/packages/core/src/server/x402ResourceServer.ts#L2292-L2324) ignores them when matching a client's accepted requirements against a freshly regenerated server requirement. The demo checks dynamic-key omission using flat primitive fields only; the full SDK also compares core payment terms, recursively matches required `extra` fields, and compares arrays by value (and `upto` facilitator verification still enforces its own 1,500-slot freshness window).

## Running the upstream Vitest suite

In an `x402-foundation/x402` checkout at [`22d347229ff7ae14c4fb535a1edfc057b51f4df0`](https://github.com/x402-foundation/x402/commit/22d347229ff7ae14c4fb535a1edfc057b51f4df0) with workspace dependencies installed:

```sh
cd typescript/packages/mechanisms/svm
./node_modules/.bin/vitest run \
  test/unit/{server.blockhash,client,upto}.test.ts \
  --pool=threads --configLoader runner --no-cache \
  -t '402 challenge|resolveBlockhash|resolveOpenSlot'
```

## Provenance and scope boundaries

- **Upstream status:** [x402-foundation/x402#4988](https://github.com/x402-foundation/x402/pull/4988) by `chenhw769` is **Open** (opened `2026-12-31`, extended to `upto` on `2027-01-01`, unmerged as of `2027-01-02`; `@x402/svm 2.35.0` is already published on npm without this fix, and PR #4988 has not yet shipped in a published release). It touches 4 files (`+48 / −16`, including 5 production lines in [`exact/server/scheme.ts`](https://github.com/x402-foundation/x402/blob/22d347229ff7ae14c4fb535a1edfc057b51f4df0/typescript/packages/mechanisms/svm/src/exact/server/scheme.ts#L180-L184) and [`upto/server/scheme.ts`](https://github.com/x402-foundation/x402/blob/22d347229ff7ae14c4fb535a1edfc057b51f4df0/typescript/packages/mechanisms/svm/src/upto/server/scheme.ts#L256-L261), regression tests in [`server.blockhash.test.ts`](https://github.com/x402-foundation/x402/blob/22d347229ff7ae14c4fb535a1edfc057b51f4df0/typescript/packages/mechanisms/svm/test/unit/server.blockhash.test.ts#L72-L178), and a patch [changeset](https://github.com/x402-foundation/x402/blob/22d347229ff7ae14c4fb535a1edfc057b51f4df0/typescript/.changeset/svm-exact-blockhash-refresh.md#L1-L5)).
- **Explicit non-extrapolations (`Refs #4578`):**
  - Routes **without** `rpcUrl` configured do not enter the refresh branch and leave the merged hints untouched.
  - This fix runs when the configured refresh throws (including RPC setup, request failure, or mid-assignment failure); it does **not** detect a healthy RPC node returning an already-expired blockhash, nor does it prevent an external proxy/CDN from caching an entire `402` HTTP response (so it does not claim to prove the live merchant root cause in [Issue #4578](https://github.com/x402-foundation/x402/issues/4578)).
  - **Cross-SDK status:** Python `exact` ([`server.py` L179–186](https://github.com/x402-foundation/x402/blob/22d347229ff7ae14c4fb535a1edfc057b51f4df0/python/x402/mechanisms/svm/exact/server.py#L179-L186)) already pops both hints on exception, and TypeScript `batch-settlement` has no blockhash refresh branch; Go [`exact`](https://github.com/x402-foundation/x402/blob/22d347229ff7ae14c4fb535a1edfc057b51f4df0/go/mechanisms/svm/exact/server/scheme.go#L343-L355) and [`upto`](https://github.com/x402-foundation/x402/blob/22d347229ff7ae14c4fb535a1edfc057b51f4df0/go/mechanisms/svm/upto/server/scheme.go#L355-L368) still return early on error without deleting prefilled keys and were left for a separate Go-scoped follow-up.
  - **Verified locally:** Node.js `22.24.0` and `24.24.0`, `pnpm 11.1.1`, `Vitest 4.1.12`, `@solana/kit 8.4.0` (no live Solana broadcast, real wallet signing, or on-chain settlement).
