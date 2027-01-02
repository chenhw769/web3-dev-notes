# Why `StdCheats.readReceipt` decodes the deployment receipt in this Forge 1.11 broadcast yet reverts on the receipt with event logs

In a single `forge script` broadcast artifact ([`fixtures/broadcast-receipts.json`](./fixtures/broadcast-receipts.json), recorded with Forge and Anvil `1.11.0`):

- **`receipts[0]`** deploys contract `0x5FbDB2315678afecb367f032d93F642f64180aa3` (`to: null`, `logs: []`).
- **`receipts[1]`** calls that contract in block `0x2` (`transactionIndex: 0x1`) after an earlier transaction in the same block already emitted two logs (`0` and `1`), emitting two events of its own:
  1. `Recorded(uint256 indexed id, uint256 value)` with `id = 7` and `data = 0x00…002a` (`abi.encode(uint256(42))`, **32 bytes**, `logIndex: "0x2"`).
  2. `Completed(uint256 indexed id)` with `id = 7` and `data = "0x"` (**0 bytes**, `logIndex: "0x3"`).

Reading index `0` in Solidity works, while reading index `1`—or reading the full `receipts` array—reverts inside `abi.decode`:

| Call on the same broadcast JSON | Baseline [`429be6ed`](https://github.com/foundry-rs/forge-std/blob/429be6ed31a005436cf769b5919680a53d3cefac/src/StdCheats.sol#L450-L465) | Synthetic legacy-key control (10 keys + 32B `uint256(42)` `data`) | Patch [`89eea0a8`](https://github.com/foundry-rs/forge-std/blob/89eea0a804f3f03ee63954c8bd8fb8caa042b06e/src/StdCheats.sol#L487-L561) (PR #963) |
| :--- | :--- | :--- | :--- |
| `readReceipt(path, 0)` (deploy, `0` logs) | **Succeeds** (`contractAddress = 0x5FbD…0aa3`, `logs.length = 0`) | **Succeeds** | **Succeeds** (reuses existing decoder) |
| `readReceipt(path, 1)` (call, `2` logs) | **Reverts** in `abi.decode(..., (RawReceipt))` | **Reverts on `42`** (`32B` `data` inferred as static `bytes32`; other values can silently misdecode) | **Succeeds** (`logIndex = 2, 3`; `transactionLogIndex = 0, 1`) |
| `readReceipts(path)` (all `2` receipts) | **Reverts** in `abi.decode(..., (RawReceipt[]))` | **Reverts on `42`** | **Succeeds** (byte-for-byte equal to individual `readReceipt` calls) |

[foundry-rs/forge-std PR #963](https://github.com/foundry-rs/forge-std/pull/963) (**Open**, submitted `2026-12-29`, compatibility fix + fixture + regression tests) routes broadcast receipts whose logs omit `transactionLogIndex` through named typed JSON decoding (`vm.parseJsonType` / `vm.parseJsonTypeArray`) and derives `transactionLogIndex` from each log's receipt-local position.

## Quick run (zero external packages, offline)

Run [repro.py](./repro.py) with Python 3.10+ (standard library only). If Foundry's `forge` binary (plus a compatible cached `solc`) is available on `PATH` or `~/.foundry/bin/forge`, `repro.py` also executes the self-contained Solidity test suite ([`test/BroadcastReceipts.t.sol`](./test/BroadcastReceipts.t.sol)) via `forge test --offline` with zero git submodules:

```sh
python3 repro.py
```

You can also run the 6 Solidity tests directly with Foundry:

```sh
forge test -vv --offline
```

## Two independent ABI traps in untyped `vm.parseJson`

When no matching struct definition is found (here JSON uses `"address"` whereas Solidity uses `logAddress`, and the log key set changed), Foundry's untyped `vm.parseJson(json, key)` falls back to sorting each JSON object's keys **alphabetically (`A–Z`)** into an unnamed ABI tuple and infers every ABI slot type from the JSON value alone:

1. **Alphabetical tuple slot shifting (`blockTimestamp` vs. missing `transactionLogIndex`):**
   - On `receipts[0]` (`logs: []`), the extra receipt key `"type": "0x2"` happens to sort *after* `"transactionIndex"` (`slot 13` after slots `0..12` of `RawReceipt`), so `abi.decode` ignores the trailing word and succeeds.
   - Inside `receipts[1].logs[*]`, the logs in this Forge `1.11.0` artifact omit `"transactionLogIndex"` and include `"blockTimestamp": "0x6b3358d7"`. Alphabetically, `"blockTimestamp"` lands at **slot 3** (between `"blockNumber"` and `"data"`), shifting `"data"` into slot 4 (`bytes logIndex`) and `"logIndex"` (dynamic `bytes`) into **slot 5 (`bool removed`)**. Even on `logs[1]` (`data: "0x"`), placing a dynamic offset word where Solidity expects a `bool` (`0` or `1`) reverts `abi.decode` (`test_AlphabeticalShiftAloneRevertsEvenOnEmptyDataLog`).
2. **32-byte (and 20-byte) even-length hex string type inference (`bytes32` / `address` vs. dynamic `bytes`):**
   - Legacy [`test/fixtures/broadcast.log.json`](https://github.com/foundry-rs/forge-std/blob/429be6ed31a005436cf769b5919680a53d3cefac/test/fixtures/broadcast.log.json) only had a 96-byte `string` payload (`"here"`, 3 ABI words), which untyped `vm.parseJson` encoded as dynamic `bytes`.
   - When an event emits a single non-indexed 32-byte ABI word—such as `uint256(42)` (`0x00…002a`) in `Recorded(uint256,uint256)`—untyped `vm.parseJson` infers a valid 66-character even-length hex string as **static `bytes32`** (and a 42-character even-length hex string as **static `address`**), omitting the dynamic offset and length words expected by [`RawReceiptLog.data` (`bytes`)](https://github.com/foundry-rs/forge-std/blob/429be6ed31a005436cf769b5919680a53d3cefac/src/StdCheats.sol#L161-L173). Reading `42` as an offset pointer reverts (`test_UntypedParseJsonRevertsOn32ByteDataEvenWithLegacyKeys`), whereas other 32-byte values (such as `uint256(320)`) can point inside the buffer and silently decode corrupted `bytes`.

## How PR #963 fixes receipt log decoding—and its explicit boundaries

- **Named typed schema (`_BROADCAST_RECEIPT_TYPE`):** [`StdCheats.sol` L188–L223](https://github.com/foundry-rs/forge-std/blob/89eea0a804f3f03ee63954c8bd8fb8caa042b06e/src/StdCheats.sol#L188-L223) defines `StdCheatsReceiptJson` and `StdCheatsLogJson` for `vm.parseJsonType` / `vm.parseJsonTypeArray`. Selecting fields by name ignores extra keys like `blockTimestamp` and `type`, maps the JSON key `"address"` (a Solidity keyword) into `_BroadcastLog.logAddress`, and forces 20- and 32-byte `data` payloads to stay dynamic `bytes`.
- **Nullable receipt addresses & virtual conversion hooks:** Typed `address` parsing rejects JSON `null` (`to: null` on deployments, `contractAddress: null` on calls), so the schema types both fields as `string` (which `vm.parseJsonType` coerces to `"null"`) and converts them via [`_receiptAddress` (L558–L561)](https://github.com/foundry-rs/forge-std/blob/89eea0a804f3f03ee63954c8bd8fb8caa042b06e/src/StdCheats.sol#L558-L561). [`_toRawReceipt` (L527–L556)](https://github.com/foundry-rs/forge-std/blob/89eea0a804f3f03ee63954c8bd8fb8caa042b06e/src/StdCheats.sol#L527-L556) wraps numeric fields with `abi.encode(...)` so virtual `rawToConvertedReceipt(s)` hooks receive 32-byte ABI words on the named path.
- **Block-wide `logIndex` vs. receipt-local `transactionLogIndex`:** In [`broadcast-receipts.json`](https://github.com/foundry-rs/forge-std/blob/89eea0a804f3f03ee63954c8bd8fb8caa042b06e/test/fixtures/broadcast-receipts.json#L19-L65), block-wide `logIndex` stays `2` and `3`, while missing `transactionLogIndex` is derived from the receipt position `i` (`0` and `1`).
- **Boundaries that cannot be extrapolated:**
  1. [`_needsNamedLogDecoding` (L520–L524)](https://github.com/foundry-rs/forge-std/blob/89eea0a804f3f03ee63954c8bd8fb8caa042b06e/src/StdCheats.sol#L520-L524) checks `keyExistsJson(key.logs[0]) && !keyExistsJson(key.logs[0].transactionLogIndex)` (for batch `readReceipts`, at least one `.logs[0]` must exist and *none* of the probed `.logs[0]` entries may contain `transactionLogIndex`), assuming a uniform log schema within each broadcast file.
  2. Individual selections without logs (`logs: []`) and older artifacts with an explicit `transactionLogIndex` (such as `broadcast.log.json`) continue using the original `vm.parseJson` path unchanged (so hypothetical legacy logs that have an explicit `transactionLogIndex` *and* 20/32-byte `data` are not routed through `_BROADCAST_RECEIPT_TYPE`).
  3. Transaction readers (`readTx1559`, `readTx1559s`) and `readEIP1559ScriptArtifact` are unchanged.

## Provenance, verification, and license

- **Upstream PR:** [foundry-rs/forge-std#963](https://github.com/foundry-rs/forge-std/pull/963) by `chenhw769` is **Open** (as of `2027-01-02`, unmerged; base [`429be6ed`](https://github.com/foundry-rs/forge-std/commit/429be6ed31a005436cf769b5919680a53d3cefac), head [`89eea0a8`](https://github.com/foundry-rs/forge-std/commit/89eea0a804f3f03ee63954c8bd8fb8caa042b06e), 3 files changed, `+202 / −1`). Upstream verification command in a full `forge-std` checkout: `forge test --match-test '^test_ReadReceipt' -vvv`.
- **Runtime environments:** [`fixtures/broadcast-receipts.json`](./fixtures/broadcast-receipts.json) was recorded from Forge & Anvil `1.11.0` (upstream PR record: `forge fmt --check`, full 228-test suite pass, and consumer compilation across six compiler configurations: Solc `0.8.13`, `0.8.38`, and `0.9.0` with and without `via_ir`). This standalone reproduction was independently executed on Forge `1.9.0` (`6056c58`, cached Solc `0.8.38`) and Python `3.12.14` & `3.14.7`.
- **License:** Excerpted `forge-std` structs, helpers, and fixtures are dual-licensed under [MIT](./LICENSE-MIT) or [Apache-2.0](./LICENSE-APACHE).
