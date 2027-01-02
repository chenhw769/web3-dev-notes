# web3-dev-notes

Minimal, locally runnable reproductions and technical breakdowns of EVM, SDK, and AI Agent × Web3 mechanics—each anchored in a real upstream open-source contribution.

Every directory is self-contained: read the README to see the counterintuitive input/output, run the reproduction locally without touching real funds, and follow the pinned source links back to the upstream repository.

## Cases

| Case | Core Question | Upstream PR & Status | Stack | Quick Run |
| :--- | :--- | :--- | :--- | :--- |
| [`prb-math-301-v2-reserves`](./prb-math-301-v2-reserves/) | Why can a Uniswap V2 reserve ratio of `3,000` silently read as `0.000000003` in `UD60x18`? | [PaulRBerg/prb-math#301](https://github.com/PaulRBerg/prb-math/pull/301) · **Merged** (`2026-12-22`, README example) | Solidity · Foundry · PRBMath | `cd prb-math-301-v2-reserves && sh setup.sh && forge test` |
| [`mcpc-570-x402-session-budget`](./mcpc-570-x402-session-budget/) | Why does an unsettled `0.60 USDC` x402 call still reduce a `$1.00` `mcpc` session budget to `$0.40` after a bridge restart? | [apify/mcpc#570](https://github.com/apify/mcpc/pull/570) · **Open** (as of `2026-12-30`, E2E tests & docs) | Node.js · x402 · EIP-3009 · MCP | `node mcpc-570-x402-session-budget/demo.mjs` |
| [`uniswap-python-519-v3-sqrt-price`](./uniswap-python-519-v3-sqrt-price/) | With `a = 10**18` and `b = a - 1`, why does `encode_sqrt_ratioX96` return `2**96` and initialize a V3 pool at tick `0` instead of `-1`? | [uniswap-python/uniswap-python#519](https://github.com/uniswap-python/uniswap-python/pull/519) · **Open** (as of `2026-12-31`, bug fix & tests) | Python · Uniswap V3 · Q64.96 | `python3 uniswap-python-519-v3-sqrt-price/repro.py` |
| [`ape-2908-precompile-empty-code`](./ape-2908-precompile-empty-code/) | When three EVM addresses all return `eth_getCode == 0x`, why does a static precompile allowlist decode an inactive precompile's empty `0x` response as `0`? | [ApeWorX/ape#2908](https://github.com/ApeWorX/ape/pull/2908) · **Open** (as of `2027-01-02`, bug fix & tests) | Python · Ape · EVM Precompiles | `python3 ape-2908-precompile-empty-code/repro.py` |
| [`x402-4988-svm-stale-blockhash`](./x402-4988-svm-stale-blockhash/) | When an x402 Solana server's RPC refresh fails, why does an empty catch block stop the buyer from fetching a fresh blockhash and slot? | [x402-foundation/x402#4988](https://github.com/x402-foundation/x402/pull/4988) · **Open** (as of `2027-01-02`, bug fix & tests) | TypeScript · x402 · Solana SVM | `node x402-4988-svm-stale-blockhash/demo.mjs` |
| [`x402-5002-go-svm-blockhash`](./x402-5002-go-svm-blockhash/) | Why can an HTTP 200 null Solana RPC reply panic a Go x402 server—and why does updating hints without maps.Clone mutate caller state? | [x402-foundation/x402#5002](https://github.com/x402-foundation/x402/pull/5002) · **Open** (as of `2027-01-02`, bug fix & tests) | Go · x402 · Solana SVM | `node x402-5002-go-svm-blockhash/demo.mjs` |
| [`x402-4973-fastapi-middleware-init`](./x402-4973-fastapi-middleware-init/) | Why do 3 free GET /health calls trigger 3 extra facilitator /supported requests in x402 FastAPI before requires_payment() runs? | [x402-foundation/x402#4973](https://github.com/x402-foundation/x402/pull/4973) · **Open** (as of `2027-01-02`, docs & examples) | Python · FastAPI · x402 | `python3 x402-4973-fastapi-middleware-init/repro.py` |
| [`ethpm-types-176-nested-tuple-abi`](./ethpm-types-176-nested-tuple-abi/) | Why can an ABI event or method produce the exact right 4-byte or Keccak selector while silently shredding nested tuple inputs until encode_topics raises ParseError? | [ApeWorX/ethpm-types#176](https://github.com/ApeWorX/ethpm-types/pull/176) · **Open** (as of `2027-01-02`, bug fix & tests) | Python · ethpm-types · Solidity ABI | `python3 ethpm-types-176-nested-tuple-abi/repro.py` |
| [`ape-2905-message-signature-bytes`](./ape-2905-message-signature-bytes/) | When bytes(sig) already returns 65-byte RSV, why did passing an Ape MessageSignature to a contract bytes parameter raise ConversionError—and why would iterating (v, r, s) produce the wrong bytes? | [ApeWorX/ape#2905](https://github.com/ApeWorX/ape/pull/2905) · **Open** (as of `2027-01-02`, bug fix, tests & docs) | Python · Ape · EVM Signatures | `python3 ape-2905-message-signature-bytes/repro.py` |

## Conventions

- **Real provenance, explicit scope:** Each case records the exact PR status, contribution type (docs, tests, or fix), pinned commit SHA, and what was *not* tested (e.g., local mocks vs. live pools or public networks).
- **Zero real funds required:** All demos run locally (Foundry local EVM / Node.js / Python) without private keys carrying real value or mainnet RPC calls.
- **License:** Original example scripts and notes in this repository are MIT-licensed ([LICENSE](./LICENSE)). Upstream source snippets keep their respective licenses (e.g., [`prb-math-301-v2-reserves/PRBMath-LICENSE.md`](./prb-math-301-v2-reserves/PRBMath-LICENSE.md)).
