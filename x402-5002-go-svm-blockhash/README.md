# When `getLatestBlockhash` degrades in Go: `err == nil` nil pointers, `recentSlot` drift, and shared `Extra` maps

In x402 on Solana (`exact` and `upto` schemes), a Go resource server with an `RPCURL` can pre-populate `extra.recentBlockhash`, `extra.lastValidBlockHeight`, and (`upto` only) `extra.recentSlot` in its `402 PaymentRequired` quote so the buyer saves an RPC round-trip. When those optional hints are absent, the Go buyer SDK already falls back to its own RPC endpoint ([`exact/client/scheme.go`](https://github.com/x402-foundation/x402/blob/1cd747610b579e6a420c9204b664b218688d6653/go/mechanisms/svm/exact/client/scheme.go#L255-L272), [`svm/utils.go`](https://github.com/x402-foundation/x402/blob/1cd747610b579e6a420c9204b664b218688d6653/go/mechanisms/svm/utils.go#L479-L505)).

Before PR #5002, three behaviors in the Go SDK broke that fallback or mutated caller state:

1. **Early return left stale hints in the 402 quote:** On a JSON-RPC `error`, both servers returned without deleting prefilled keys. In `upto`, even if `recentBlockhash` was empty and the buyer fetched a fresh blockhash, a leftover facilitator `recentSlot` skipped `getSlot` and caused the buyer to lock `openSlot` to the stale slot (`"12345"` instead of `"98765"`).
2. **HTTP 200 `null` JSON returned `err == nil` with nil pointers:** In [`github.com/gagliardetto/solana-go` v1.23.0](https://github.com/x402-foundation/x402/blob/1cd747610b579e6a420c9204b664b218688d6653/go/go.mod#L11), `GetLatestBlockhash` returns `(*GetLatestBlockhashResult, error)` containing `Value *LatestBlockhashResult`. Unmarshaling `{"result": null}` yields `(nil, nil)`—panicking `exact` and leaving stale hints in `upto`. Unmarshaling `{"result": {"value": null}}` yields `latest != nil` with `latest.Value == nil` and `err == nil`—panicking **both** Go servers.
3. **Value-passed structs still share `map[string]interface{}`:** Calling `ExactSvmScheme.EnhancePaymentRequirements` directly passes `types.PaymentRequirements` by value, yet the copied `Extra` field still references the same underlying Go map. Without `maps.Clone`, writing or deleting keys mutates the caller's `Extra` map (or a previously returned quote passed back in) in place.

[x402-foundation/x402 PR #5002](https://github.com/x402-foundation/x402/pull/5002) (**Open**, Ready for review as of `2027-01-02`, 16/16 CI checks passing, `Refs #4578` & [#4988 comment](https://github.com/x402-foundation/x402/pull/4988#issuecomment-8264159627)) clones an existing `requirements.Extra` on the `exact` RPC path and deletes stale hints across all three failure modes in both Go servers.

## Quick run (zero dependencies)

Run [`demo.mjs`](./demo.mjs) with Node.js 18+. No third-party npm packages, wallet, or external Solana RPC are required. It boots a local `127.0.0.1` JSON-RPC HTTP stub (`node:http`, falling back to in-memory dispatch if local TCP bind is restricted) and asserts every case below:

```sh
node demo.mjs
```

| Scenario (prefilled stale hash `5Tx8F3…`, slot `"12345"`; buyer RPC holds `4vJ9JU…`, slot `98765`) | Baseline [`3b0b1d77`](https://github.com/x402-foundation/x402/blob/3b0b1d77a092403b706d46a2aa960f2012f3ca1e/go/mechanisms/svm/exact/server/scheme.go#L343-L355) (`exact`) | Baseline [`3b0b1d77`](https://github.com/x402-foundation/x402/blob/3b0b1d77a092403b706d46a2aa960f2012f3ca1e/go/mechanisms/svm/upto/server/scheme.go#L355-L368) (`upto`) | PR [`1cd74761`](https://github.com/x402-foundation/x402/commit/1cd747610b579e6a420c9204b664b218688d6653) (`exact` & `upto`) |
| :--- | :--- | :--- | :--- |
| Seller RPC returns JSON-RPC `error` (`-32000`) | Leaks stale `5Tx8F3…` | Leaks stale `5Tx8F3…` & `recentSlot` → buyer uses `openSlot="12345"` | Drops hints → buyer fetches `4vJ9JU…` (+ `openSlot="98765"`) |
| Seller RPC returns HTTP 200 `{"result": null}` | **Nil-pointer panic** | Leaks stale `5Tx8F3…` & `recentSlot` → buyer uses `openSlot="12345"` | Drops hints → buyer fetches `4vJ9JU…` (+ `openSlot="98765"`) |
| Seller RPC returns HTTP 200 `{"result": {"value": null}}` | **Nil-pointer panic** | **Nil-pointer panic** | Drops hints → buyer fetches `4vJ9JU…` (+ `openSlot="98765"`) |
| `upto` with only facilitator `recentSlot="12345"` prefilled + RPC error | N/A | Buyer refreshes hash `4vJ9JU…`, **reuses stale `openSlot="12345"`** | Drops `recentSlot` → buyer calls `getSlot` (`openSlot="98765"`) |
| Direct `exact` Call 1 (RPC ok) → Call 2 (RPC error) on `Extra={"memo":"abc"}` | Mutates caller `Extra`; Call 2 leaks Call 1's `5Tx8F3…` | Already allocates fresh merged map ([`L306–312`](https://github.com/x402-foundation/x402/blob/1cd747610b579e6a420c9204b664b218688d6653/go/mechanisms/svm/upto/server/scheme.go#L306-L312)) | `maps.Clone` keeps caller & Call 1 intact; Call 2 omits hints |

> **Note:** In `demo.mjs` output, `txHash` denotes the Solana transaction's `recentBlockhash` lifetime field (not a transaction signature).

## What PR #5002 changes—and what it deliberately leaves unchanged

- **Shallow-clone `requirements.Extra` on the `exact` RPC path:** [`ExactSvmScheme.EnhancePaymentRequirements`](https://github.com/x402-foundation/x402/blob/1cd747610b579e6a420c9204b664b218688d6653/go/mechanisms/svm/exact/server/scheme.go#L239-L244) calls `maps.Clone(requirements.Extra)` when `requirements.Extra != nil` and `s.config != nil && s.config.RPCURL != ""`. (Note: the higher-level [`x402ResourceServer.BuildPaymentRequirements`](https://github.com/x402-foundation/x402/blob/1cd747610b579e6a420c9204b664b218688d6653/go/server.go#L872-L885) calls `mergeExtraFields`, which allocates a fresh top-level map whenever either source is non-empty and returns `nil` when both are empty; `maps.Clone` protects direct callers of `ExactSvmScheme.EnhancePaymentRequirements` and reused `PaymentRequirements` values.)
- **Guard nested nil pointers and delete coupled hints:** [`exact.enrichRecentBlockhash`](https://github.com/x402-foundation/x402/blob/1cd747610b579e6a420c9204b664b218688d6653/go/mechanisms/svm/exact/server/scheme.go#L346-L360) deletes `recentBlockhash` and `lastValidBlockHeight` whenever `err != nil || latestBlockhash == nil || latestBlockhash.Value == nil`. [`upto.enrichBlockhashHints`](https://github.com/x402-foundation/x402/blob/1cd747610b579e6a420c9204b664b218688d6653/go/mechanisms/svm/upto/server/scheme.go#L355-L371) applies the same three-way guard and deletes `recentBlockhash`, `lastValidBlockHeight`, and `recentSlot`, preserving `memo`, `feePayer`, and `upto`'s `receiverAuthorizer`.
- **Routes without `RPCURL` keep existing behavior:** When `RPCURL` is empty, both servers skip the blockhash refresh and its failure cleanup. `upto` still builds a fresh merged map, while direct `exact` calls may still update other fields (such as `feePayer`) in the caller's map.
- **Explicit `extensionKeys` keep existing priority:** The standard HTTP path ([`go/http/server.go`](https://github.com/x402-foundation/x402/blob/1cd747610b579e6a420c9204b664b218688d6653/go/http/server.go#L560-L576) → [`BuildPaymentRequirementsFromConfig`](https://github.com/x402-foundation/x402/blob/1cd747610b579e6a420c9204b664b218688d6653/go/server.go#L1844-L1868)) passes an empty extension key slice. Low-level callers that explicitly pass hint names in `extensionKeys` when `supportedKind.Extra` contains those keys retain the post-refresh extension copy loop ([`exact` L279–288](https://github.com/x402-foundation/x402/blob/1cd747610b579e6a420c9204b664b218688d6653/go/mechanisms/svm/exact/server/scheme.go#L279-L288), [`upto` L339–345](https://github.com/x402-foundation/x402/blob/1cd747610b579e6a420c9204b664b218688d6653/go/mechanisms/svm/upto/server/scheme.go#L339-L345)).
- **Non-null partial objects and live merchant caches (`Refs #4578`):** Non-null JSON objects with an omitted `blockhash` field or zero `context.slot`, client-side `lastValidBlockHeight` expiry checks, and external HTTP/CDN caching of 402 responses described in [Issue #4578](https://github.com/x402-foundation/x402/issues/4578) are outside this patch.

## Running the upstream Go test suite

In an `x402-foundation/x402` checkout at [`1cd747610b579e6a420c9204b664b218688d6653`](https://github.com/x402-foundation/x402/commit/1cd747610b579e6a420c9204b664b218688d6653) with Go `1.26.10` or newer:

```sh
cd go
go test -race -count=1 -v \
  -run 'TestEnhancePaymentRequirements(RecentBlockhash|DropsStaleHints)$' \
  ./mechanisms/svm/exact/server ./mechanisms/svm/upto/server
```

## Provenance and verification scope

- **Upstream status:** [x402-foundation/x402#5002](https://github.com/x402-foundation/x402/pull/5002) by `chenhw769` is **Open** (opened `2027-01-01`, Ready for review as of `2027-01-02`, unmerged; 16/16 GitHub Actions checks passing, including 3/3 `Check Go` jobs). It touches 5 files (`+115 / −35`: `+11 / −3` server source, `+101 / −32` tests, `+3` changelog fragment).
- **Evidence separation:** `node demo.mjs` executes a zero-dependency Node.js (`v26.7.0`) behavioral model covering the selected failure cases, buyer hint fallback, and shared-map mutation (including a synthetic `naive_delete_no_clone` counterfactual variant), omitting full Solana transaction serialization and `getAccountInfo` calls. Native Go behavior was verified against `Go 1.26.10` and `solana-go v1.23.0` (`make fmt`, `make lint`, `make test` across 61 packages, 28 paired loopback scenarios including three baseline seller panics with an unsigned no-op signer) and in upstream GitHub Actions Linux `amd64` CI ([`test-go` job](https://github.com/x402-foundation/x402/actions/runs/53105657641/job/164949260544)).
- **Not verified:** Real wallet signing, on-chain Solana transaction broadcast/settlement, or live merchant CDN caching.
