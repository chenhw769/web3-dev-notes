# When an EVM revert returns `0x` (zero bytes), how does Hardhat 3's Solidity test summary still explain why it failed?

A zero-dependency Node.js reproduction anchored in [NomicFoundation/hardhat#8961](https://github.com/NomicFoundation/hardhat/pull/8961) (**Open** as of `2027-01-02`, end-to-end integration test contribution addressing [#6642](https://github.com/NomicFoundation/hardhat/issues/6642), `Closes #6642`).

## Counterintuitive Contrast Upfront

In [`RevertReasons.t.sol`](https://github.com/NomicFoundation/hardhat/blob/472079007fac7b8180256412460d61649f8bb6e0/packages/hardhat/test/fixture-projects/solidity-test-revert-reasons/test/RevertReasons.t.sol#L8-L35), five Solidity test functions revert in five distinct ways:

1. `testUnknownSelector()` calls `ITarget(address(this)).missing()` on a contract with **no `fallback`**. The EVM returns **`0x` (0 bytes)**, and EDR's execution-status fallback reason is just `"EvmError: Revert"`.
2. `testReasonString()` executes `revert("insufficient balance")`, returning full `Error(string)` ABI-encoded revert data—yet Hardhat's Solidity stack-trace frame mapper **returns `undefined`** for `REVERT_ERROR`!

Look at what happens in [`reporter.ts` (`L267–280`)](https://github.com/NomicFoundation/hardhat/blob/6a36d9e89e9188354b9ff0ba7f4b1a408d4ad7a6/packages/hardhat/src/internal/builtin-plugins/solidity-test/reporter.ts#L267-L280) if either diagnostic source is ignored vs. when both layers work together:

| Failing Solidity test | EVM return data | Ignore `failure.reason` (Layer 1 + `"Unknown error"` default) | Ignore Layer 1 (`failure.reason` only) | Hardhat 3 two-layer summary (`Layer 1` if nonempty, otherwise `Layer 2`) |
| :--- | :--- | :--- | :--- | :--- |
| `testUnknownSelector()` (`missing()`) | **`0x` (0 bytes)** | `Function selector was not recognized and there's no fallback function` | **`EvmError: Revert`** *(opaque!)* | **`Function selector was not recognized and there's no fallback function`** *(Layer 1)* |
| `testReasonString()` (`revert("...")`) | `0x08c379a0…` (100B `Error(string)`) | **`Unknown error`** *(`REVERT_ERROR → undefined`!)* | `insufficient balance` | **`insufficient balance`** *(Layer 2)* |
| `testPanic()` (`assert(false)`) | `0x4e487b71…01` (36B `Panic(uint256)`) | `reverted with panic code 0x1 (Assertion error)` | `panic: assertion failed (0x01)` | **`reverted with panic code 0x1 (Assertion error)`** *(Layer 1)* |
| `testCustomError()` (`InsufficientBalance(2, 5)`) | `0xcf479181…` (68B, in ABI) | `reverted with custom error 'InsufficientBalance(2, 5)'` | `InsufficientBalance(2, 5)` | **`reverted with custom error 'InsufficientBalance(2, 5)'`** *(Layer 1)* |
| `testUnknownCustomError()` (`UnknownError(42)` via Yul) | `0x9c91ceee…002a` (36B, not in ABI) | `reverted with an unrecognized custom error (return data: 0x9c91ceee…002a)` | `custom error 0x9c91ceee: \0…\0*` *(UTF-8 decoded)* | **`reverted with an unrecognized custom error (return data: 0x9c91ceee…002a)`** *(Layer 1)* |

## Quick Run

Run [demo.mjs](./demo.mjs) with Node.js 20+ (zero external npm dependencies):

```sh
node demo.mjs
```

To execute the full integration test inside an upstream `NomicFoundation/hardhat` checkout at PR commit [`47207900`](https://github.com/NomicFoundation/hardhat/commit/472079007fac7b8180256412460d61649f8bb6e0):

```sh
pnpm test:file packages/hardhat/test/internal/builtin-plugins/solidity-test/revert-reasons.ts
```

## Why Two Layers Exist—and Why Order-Independent Pairing Matters

1. **Layer 1 — Call-trace heuristics on the final stack frame ([`reporter.ts` L269–273](https://github.com/NomicFoundation/hardhat/blob/6a36d9e89e9188354b9ff0ba7f4b1a408d4ad7a6/packages/hardhat/src/internal/builtin-plugins/solidity-test/reporter.ts#L269-L273) & [`stack-trace-solidity-errors.ts` L36–70](https://github.com/NomicFoundation/hardhat/blob/6a36d9e89e9188354b9ff0ba7f4b1a408d4ad7a6/packages/hardhat/src/internal/builtin-plugins/solidity-test/stack-trace-solidity-errors.ts#L36-L70)):**
   - Even when EVM returndata is empty (`0x`), EDR's [`error_inferrer.rs`](https://github.com/NomicFoundation/edr/blob/223391d4a45ca977cd2e3f510aba17a68615c2eb/crates/edr_solidity/src/error_inferrer.rs#L2051-L2079) ([entry construction L319–331](https://github.com/NomicFoundation/edr/blob/223391d4a45ca977cd2e3f510aba17a68615c2eb/crates/edr_solidity/src/error_inferrer.rs#L319-L331)) inspects the call frame and recognized target contract metadata, emitting `UNRECOGNIZED_FUNCTION_WITHOUT_FALLBACK_ERROR`.
   - When revert bytes are present, it also formats `PANIC_ERROR` via [`panicErrorCodeToMessage`](https://github.com/NomicFoundation/hardhat/blob/6a36d9e89e9188354b9ff0ba7f4b1a408d4ad7a6/packages/hardhat-utils/src/panic-errors.ts#L17-L25) and both ABI-declared and ABI-missing `CUSTOM_ERROR` entries ([`error_inferrer.rs` L487–507](https://github.com/NomicFoundation/edr/blob/223391d4a45ca977cd2e3f510aba17a68615c2eb/crates/edr_solidity/src/error_inferrer.rs#L487-L507)).
2. **Layer 2 — Handoff to `failure.reason` ([`stack-trace-solidity-errors.ts` L61–63](https://github.com/NomicFoundation/hardhat/blob/6a36d9e89e9188354b9ff0ba7f4b1a408d4ad7a6/packages/hardhat/src/internal/builtin-plugins/solidity-test/stack-trace-solidity-errors.ts#L61-L63) & [`reporter.ts` L274–279](https://github.com/NomicFoundation/hardhat/blob/6a36d9e89e9188354b9ff0ba7f4b1a408d4ad7a6/packages/hardhat/src/internal/builtin-plugins/solidity-test/reporter.ts#L274-L279)):**
   - Unlike Hardhat's JSON-RPC network stack-trace formatter (which wraps valid `Error(string)` `REVERT_ERROR` data in `"VM Exception while processing transaction: reverted with reason string '...'"`), the native Solidity test mapper returns `undefined` for `REVERT_ERROR` so `reporter.ts` falls through to EDR's unwrapped `failure.reason` (`"insufficient balance"`).
3. **Order-independent integration assertion ([`revert-reasons.ts` L14–41](https://github.com/NomicFoundation/hardhat/blob/472079007fac7b8180256412460d61649f8bb6e0/packages/hardhat/test/internal/builtin-plugins/solidity-test/revert-reasons.ts#L14-L41)):**
   - EDR executes Solidity tests in parallel, so report ordering should not be part of the test's assertion contract. PR `#8961` invokes the real `["test", "solidity"]` task with `testSummaryIndex: 1`, strips ANSI escape sequences via `node:util`'s `stripVTControlCharacters`, and maps `RevertReasonsTest#<name>()` → `Error: <reason>` into a dictionary (`assert.deepEqual`), holding across all `5! = 120` simulated result permutations.

## Provenance & Explicit Boundaries

- **Upstream PR & attribution:** [NomicFoundation/hardhat#8961](https://github.com/NomicFoundation/hardhat/pull/8961) by `chenhw769` is **Open** (as of `2027-01-02`, unmerged; base [`6a36d9e8`](https://github.com/NomicFoundation/hardhat/commit/6a36d9e89e9188354b9ff0ba7f4b1a408d4ad7a6), head [`47207900`](https://github.com/NomicFoundation/hardhat/commit/472079007fac7b8180256412460d61649f8bb6e0), `hardhat 3.25.0`, `@nomicfoundation/edr 0.27.2`, `solc 0.8.28`). It is a **test-only contribution (`+92 / −0` across 5 files)**; the underlying revert decoding and stack-trace inference were already implemented upstream in EDR (see [#6642 comment](https://github.com/NomicFoundation/hardhat/issues/6642#issuecomment-2853874521)).
- **Verified locally vs. PR record:** `node demo.mjs` was executed locally on Node.js `v26.7.0` (`120` permutations + 2 single-layer drop mutations); full monorepo `pnpm build`, `pnpm lint`, and `pnpm test` (`Node 26.7.0`, `pnpm 12.25.1`) are cited from the PR `#8961` record.
- **Non-extrapolation boundary:** These exact messages apply to Hardhat 3's **native Solidity test failure summary** (`solidity-test/reporter.ts`), not to JSON-RPC `eth_call` / TypeScript test `VM Exception while processing transaction...` error strings.
