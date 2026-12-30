# Why an unsettled x402 call still counts against the mcpc session budget

The payer has **2.00 USDC**. The recipient has **0.00**. The bridge just restarted. Why does another **0.60 USDC** tool call under a **`$1.00`** cap fail with **`$0.40 left`**?

In this `mcpc` session the cap limits the amount authorized. The token balance changes later, when the transfer succeeds. The local test deliberately delays that transfer until after the restart.

## Run the offline example

With Node.js 22.12+ installed, open the folder containing [demo.mjs](./demo.mjs) and run

```sh
node demo.mjs
```

```text
Model | session cap $1.00 | payer 2.00 | recipient 0.00 USDC
saved x402AuthorizedAtomic = "600000"
echo message:=paid | echo: paid | still unsettled
New process, same session | payer 2.00 | recipient 0.00 USDC
echo message:=again | payment refused | $0.40 left | exit 1
Simulated settlement | payer 1.40 | recipient 0.60 USDC
```

This teaching model starts two real child processes and passes the budget between them in a temporary file. The second child exits with code 1 as expected. The parent checks the results, removes the temporary directory and exits with code 0. Signing, the tool and settlement are simulated. No packages, network access or wallet are needed.

## What the PR test actually runs

1. Start a local session with `--x402 exact --x402-budget 1`. An initial control request (`message:=other`) names USDC but supplies a different asset address. It exits with code 2 and sends no payment. The client compares the address with its built-in entry for the requested network.
2. For `echo message:=paid`, the x402 v2 challenge asks for `"600000"` atomic units, or 0.60 USDC. The client checks the remaining budget before signing an off-chain EIP-3009 authorization with viem.
3. Before retrying, the bridge waits for the cumulative amount to be saved in `sessions.json` as `"x402AuthorizedAtomic": "600000"`. The fixture reads the payment from `_meta["x402/payment"]`, logs it separately in `payments.jsonl` and echoes the input `paid`. This echo provides no evidence of settlement.
4. Restart the same session's bridge. When `echo message:=again` needs payment, the bridge reloads the cap and total. The difference is `1000000 - 600000 = 400000` atomic units, displayed as `$0.40`. The CLI exits with code 1 before signing a second payment. The fixture still has just one payment.
5. A local relayer redeems that authorization. The payer goes from 2.00 to 1.40 USDC. The recipient goes from 0.00 to 0.60. The session still has `$0.40` available.

**Why save first?** If the client sent the first authorization and restarted before recording it, it could forget the commitment. Two distinct valid authorizations of 0.60 could then settle for 1.20 USDC in total. This is a hypothetical comparison. The PR exercises an explicit bridge restart with a single delivered authorization. A restart after saving but before sending could leave budget reserved for a payment that never reaches the server.

## Reproduce the original E2E test

[apify/mcpc#570](https://github.com/apify/mcpc/pull/570) covers the local x402 item in [#550](https://github.com/apify/mcpc/issues/550). As of 2026-12-30 it was open, unmerged and had no submitted reviews. The [six changed files](https://github.com/apify/mcpc/pull/570/files) cover tests, test server support and instructions only. The package version at the PR head is [0.9.0](https://github.com/apify/mcpc/blob/e8ce985a8d583434d9fc9d19151a0a949f3e5a58/package.json#L1-L4). The [v0.9.0 release already restores the budget](https://github.com/apify/mcpc/blob/v0.9.0/src/bridge/index.ts#L1426-L1459), but lacks this suite.

Use Bash, Git, Node.js 22.12+, npm, pnpm, jq, Foundry's `anvil` and `cast`, and native `solc` (>=0.8.20 and <0.10.0). Put them on PATH. Fetching the source and uncached dependencies requires network access. The test runs locally with a disposable wallet. It uses Anvil with chain ID `84532` and a simplified `TestUSDC` at the [Base Sepolia USDC address](https://developers.circle.com/stablecoins/usdc-contract-addresses). No public chain, live USDC contract, remote facilitator or `upto` scheme is exercised.

Run from a directory where `mcpc-570` does not yet exist.

```bash
(
set -e
mkdir mcpc-570
cd mcpc-570
git init -q
ref=e8ce985a8d583434d9fc9d19151a0a949f3e5a58
git fetch --depth=1 https://github.com/apify/mcpc.git "$ref"
git checkout --detach "$ref"
pnpm install --frozen-lockfile --ignore-scripts
./test/e2e/run.sh --verbose x402/
./test/e2e/run.sh --verbose --server-protocol modern x402/
)
```

Verified on macOS with Node 26.7.0, pnpm 11.25.0, Anvil/Cast 1.9.0 and native solc 0.8.38. Each run reported **5 cases passed, 0 failed** in **one suite, 0 skipped**. The legacy and modern test servers use MCP `2025-11-25` and `2026-07-28`, respectively. Check the counts. Bun or a missing chain tool can produce a successful exit with a skipped suite.

## Source pointers

- Local-chain setup & assertions · [`local-chain.test.sh#L5-L42`](https://github.com/apify/mcpc/blob/e8ce985a8d583434d9fc9d19151a0a949f3e5a58/test/e2e/suites/x402/local-chain.test.sh#L5-L42) · [`local-chain.test.sh#L48-L119`](https://github.com/apify/mcpc/blob/e8ce985a8d583434d9fc9d19151a0a949f3e5a58/test/e2e/suites/x402/local-chain.test.sh#L48-L119)
- Simplified local token contract · [`TestUSDC.sol#L13-L53`](https://github.com/apify/mcpc/blob/e8ce985a8d583434d9fc9d19151a0a949f3e5a58/test/e2e/suites/x402/TestUSDC.sol#L13-L53)
- Test server reading `_meta["x402/payment"]` · [`fixtures.ts#L496-L522`](https://github.com/apify/mcpc/blob/e8ce985a8d583434d9fc9d19151a0a949f3e5a58/test/e2e/server/fixtures.ts#L496-L522)
- USDC address check & EIP-3009 signing · [`signer.ts#L129-L165`](https://github.com/apify/mcpc/blob/e8ce985a8d583434d9fc9d19151a0a949f3e5a58/src/lib/x402/signer.ts#L129-L165) · [`signer.ts#L420-L475`](https://github.com/apify/mcpc/blob/e8ce985a8d583434d9fc9d19151a0a949f3e5a58/src/lib/x402/signer.ts#L420-L475)
- Signing & persistence order · [`budget.ts#L103-L129`](https://github.com/apify/mcpc/blob/e8ce985a8d583434d9fc9d19151a0a949f3e5a58/src/lib/x402/budget.ts#L103-L129)
- Bridge budget recovery & retry · [`bridge/index.ts#L1435-L1531`](https://github.com/apify/mcpc/blob/e8ce985a8d583434d9fc9d19151a0a949f3e5a58/src/bridge/index.ts#L1435-L1531)
- Run docs · [`test/README.md#L119-L124`](https://github.com/apify/mcpc/blob/e8ce985a8d583434d9fc9d19151a0a949f3e5a58/test/README.md#L119-L124)
- [Session file replacement](https://github.com/apify/mcpc/blob/e8ce985a8d583434d9fc9d19151a0a949f3e5a58/src/lib/sessions.ts#L89-L116) · [Payment metadata](https://github.com/apify/mcpc/blob/e8ce985a8d583434d9fc9d19151a0a949f3e5a58/src/lib/x402/fetch-middleware.ts#L726-L781) · [MCP server versions](https://github.com/apify/mcpc/blob/e8ce985a8d583434d9fc9d19151a0a949f3e5a58/test/e2e/lib/framework.sh#L790-L794) · [ERC-3009](https://github.com/ethereum/ERCs/blob/master/ERCS/erc-3009.md)
