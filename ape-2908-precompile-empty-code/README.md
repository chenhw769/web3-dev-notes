# When `eth_getCode` is `0x`: active precompiles vs. silent-zero decoding

On the same local EVM chain (`PragueVM`), all three addresses below return `eth_getCode == 0x` (zero bytes of account bytecode):

- `0x0000000000000000000000000000000000000002` — active `SHA-256` precompile
- `0x0000000000000000000000000000000000000100` — `P256VERIFY`, listed in static precompile tables but **inactive** on `PragueVM`
- `0x1E010D9BAEf8D1405EdcE7B9E95cc4CbeCe29fdC` — ordinary contract address before deployment

Gating read-only calls on `codesize > 0` blocks real precompiles like `0x02` before `eth_call` is ever sent. Bypassing the check via a static precompile allowlist creates a subtler failure: `0x100` returns empty bytes `0x` without reverting, and a lenient ABI decoder pads `0x` into the integer **`0`**.

[ApeWorX/ape PR #2908](https://github.com/ApeWorX/ape/pull/2908) (**Open**, submitted `2027-01-02`, `Refs #2705`) sends the read-only `eth_call` for non-zero codeless addresses and enforces non-empty `returndata` before decoding by default.

## Quick run (zero dependencies)

Run [repro.py](./repro.py) with Python 3.10+. No third-party packages, wallet, or RPC endpoint are required. If both `eth-tester` and a compatible `py-evm` backend (`eth-tester[py-evm]`) are installed in the active environment, the script also cross-checks the raw `eth_getCode` and `eth_call` responses against a local `PyEVMBackend`.

```sh
python3 repro.py
```

| Target (`eth_getCode == 0x` on all three) | Raw `eth_call` output | Baseline [`ff2abfa1`](https://github.com/ApeWorX/ape/blob/ff2abfa1c61d2ab08aeef359d1680317ddc4ffd2/src/ape/contracts/base.py#L304-L318) | Naive static allowlist | Patch [`528c1886`](https://github.com/ApeWorX/ape/blob/528c188608b468683173cf7ed85b6200d6130083/src/ape/contracts/base.py#L132-L161) |
| :--- | :--- | :--- | :--- | :--- |
| `0x02` · active `SHA-256` (`hashPayload(b"ape-precompile")`) | `0x45681d309f14…` (32 B) | `ContractNotDeployedError` | `0x45681d309f14…` | `0x45681d309f14…` |
| `0x100` · inactive `P256VERIFY` (`verify(b"\x01"*32) -> uint256`) | `0x` (0 B) | `ContractNotDeployedError` | **`0` (silent zero!)** | `ContractNotDeployedError` |
| `0x1E01…29fdC` · undeployed contract (`oraclePx(3) -> uint64`) | `0x` (0 B) | `ContractNotDeployedError` | `ContractNotDeployedError` | `ContractNotDeployedError` |

> **Note on `verify(bytes32)`:** `verify(bytes32) -> uint256` is a synthetic 36-byte test ABI used in the PR suite to verify inactive-address handling on `PragueVM`. Native `P256VERIFY` expects 160 raw bytes of input under [EIP-7951](https://eips.ethereum.org/EIPS/eip-7951).

## Two different meanings of `0x`

1. **`eth_getCode(address) == 0x`** only proves no contract bytecode is stored in account state. Precompiles are implemented natively by the client and can execute even when their account bytecode is empty (as in the three `PragueVM` targets above, though some networks optionally place stub bytecode at precompile addresses).
2. **`eth_call(address) == 0x` (0 bytes)** means the call returned zero bytes. An active precompile can also return empty data (for instance, `0x04` Identity on empty input, or `ECRECOVER` / `P256VERIFY` on invalid input). PR #2908 treats empty return data as an error **by default** for codeless addresses (`require_returndata=True` with `raise_on_revert=True`) to prevent silent-zero decoding.

In the EVM, calling an address with no code and no active precompile does not revert—there is no contract bytecode to execute, and the call returns empty bytes (`0x`, 0 bytes, distinct from a 32-byte ABI-encoded zero `0x00…00`). Because [`Ethereum.decode_returndata`](https://github.com/ApeWorX/ape/blob/528c188608b468683173cf7ed85b6200d6130083/src/ape_ethereum/ecosystem.py#L773-L783) constructs a tuple of zeros (`(0,)`) when return data is completely empty (while short non-empty integers are padded separately in [`ape/utils/abi.py`](https://github.com/ApeWorX/ape/blob/528c188608b468683173cf7ed85b6200d6130083/src/ape/utils/abi.py#L26-L54)), trusting [`PRECOMPILE_ADDRESSES`](https://github.com/ApeWorX/ape/blob/528c188608b468683173cf7ed85b6200d6130083/src/ape/utils/misc.py#L433-L469) statically turns an unactivated precompile (`0x100` on `PragueVM`) into a silent `0`.

## What PR #2908 changes—and what it deliberately does not

- **Read-only calls probe first, guard before decode:** [`ContractCallHandler.__call__`](https://github.com/ApeWorX/ape/blob/528c188608b468683173cf7ed85b6200d6130083/src/ape/contracts/base.py#L323-L336) passes `require_returndata=not is_contract` to [`ContractCall`](https://github.com/ApeWorX/ape/blob/528c188608b468683173cf7ed85b6200d6130083/src/ape/contracts/base.py#L132-L161) (while still rejecting `ZERO_ADDRESS` upfront). When `require_returndata=True` and `raise_on_revert=True` (the default), empty `returndata` (without an explicit `CallResult.revert`) raises `ContractNotDeployedError` ([introduced in #2862](https://github.com/ApeWorX/ape/pull/2862) for [#2715](https://github.com/ApeWorX/ape/issues/2715)). Passing `raise_on_revert=False` bypasses that exception and preserves existing raw/zero-filled fallback behavior.
- **State-changing contract method transactions stay protected:** [`ContractTransactionHandler`](https://github.com/ApeWorX/ape/blob/528c188608b468683173cf7ed85b6200d6130083/src/ape/contracts/base.py#L530-L543) still runs `_validate_is_contract()` upfront so this contract transaction path continues rejecting codeless targets before broadcasting.
- **Narrow explorer skip:** [`ContractCache.get`](https://github.com/ApeWorX/ape/blob/528c188608b468683173cf7ed85b6200d6130083/src/ape/managers/_contractscache.py#L686-L710) and [`ContractCache.instance_at`](https://github.com/ApeWorX/ape/blob/528c188608b468683173cf7ed85b6200d6130083/src/ape/managers/_contractscache.py#L852-L869) skip `ExplorerAPI.get_contract_type()` on codeless addresses **only** when a local `ContractType` or `abi` was already supplied and `replace=False`. Calling `Contract(addr)` without a local ABI (for example on a fork pinned before deployment) still queries the explorer.
- **Selector boundary (`Refs #2705`):** Core calls still prepend the 4-byte method selector via [`Ethereum.encode_transaction`](https://github.com/ApeWorX/ape/blob/528c188608b468683173cf7ed85b6200d6130083/src/ape_ethereum/ecosystem.py#L914-L928). In the `0x02` test, `SHA-256` hashes the full 100-byte ABI calldata (`0xc58b0a4d` + 96 bytes), not the raw 14-byte payload alone. Network-specific precompiles whose official examples use selector-less raw arguments—such as HyperEVM's `0x0807` `oraclePx` example in [Issue #2705](https://github.com/ApeWorX/ape/issues/2705) (32 bytes vs. 36 bytes with `0xc0f0f5ef`)—belong in their ecosystem plugin (`ape-hyperliquid`).

## Running the upstream Ape test suite

In an `ApeWorX/ape` checkout at [`528c188608b468683173cf7ed85b6200d6130083`](https://github.com/ApeWorX/ape/commit/528c188608b468683173cf7ed85b6200d6130083) with test dependencies installed:

```sh
python -m pytest -v \
  tests/functional/test_contract_call_handler.py \
  tests/functional/test_contracts_cache.py \
  -k precompile
```

## Provenance and scope

- **Upstream status:** [ApeWorX/ape#2908](https://github.com/ApeWorX/ape/pull/2908) by `chenhw769` is **Open** (Ready for review as of `2027-01-02`, unmerged). It modifies 2 source files and 2 functional test files (`+210 / −8`).
- **Verified locally:** CPython `3.12.14`, `eth-tester 0.14.0b1` (`py-evm 0.12.1b1`), `web3 8.0.0`, `eth-abi 6.0.0`; 331 functional tests across five contract/cache suites, `ruff`, `mdformat`, and `mypy` passed.
- **Not verified:** Live HyperEVM RPC (`https://rpc.hyperliquid-testnet.xyz/evm`), `ape-hyperliquid` selector-less encoding, or Geth live-process integration tests.
