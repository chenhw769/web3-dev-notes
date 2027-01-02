# When `bytes(sig)` returns 65-byte RSV, why does passing `sig` to a contract `bytes` parameter fail?

In [Ape](https://github.com/ApeWorX/ape), signing a message (`sig = account.sign_message("Hello Apes!")`) returns a [`MessageSignature`](https://github.com/ApeWorX/ape/blob/ff2abfa1c61d2ab08aeef359d1680317ddc4ffd2/src/ape/types/signatures.py#L137-L140) dataclass that deliberately implements **two different Python protocols**:

- **`bytes(sig)` (`__bytes__` → `encode_rsv()`)** left-pads `r` and `s` to 32 bytes each and appends `v`, producing **65 bytes in `r || s || v` (`RSV`) order** for standard Ethereum message signatures—the 65-byte layout used by OpenZeppelin `ECDSA.recover(bytes32, bytes)` (while ERC-1271 `isValidSignature(bytes32, bytes)` accepts an arbitrary dynamic `bytes` signature whose payload format is defined by the implementing contract).
- **`tuple(sig)` (`__iter__`)** yields **`(v, r, s)`** (`int`, `bytes`, `bytes` in **`VRS` order**) so Python tuple unpacking (`v, r, s = sig`) works cleanly.

On baseline [`ff2abfa1`](https://github.com/ApeWorX/ape/commit/ff2abfa1c61d2ab08aeef359d1680317ddc4ffd2), passing `bytes(sig)` to a contract method taking dynamic `bytes` works, whereas passing `sig` directly raises **`ConversionError`**. Worse, if a converter hypothetically encoded `v` as 1 byte and concatenated `(v, r, s)` in iteration order, it would flip the byte order to `VRS` and leave short `r` / `s` values unpadded.

[ApeWorX/ape PR #2905](https://github.com/ApeWorX/ape/pull/2905) (**Open**, submitted `2026-12-29`, verified as of `2027-01-02`, `Refs #2601`) registers `MessageSignatureConverter` ahead of `HexIterableConverter` so `MessageSignature` arguments convert via `bytes(sig)` (`65-byte RSV`) while explicit `sig.encode_vrs()` calls continue passing through untouched.

## Quick run (zero dependencies)

Run [repro.py](./repro.py) with Python 3.10+. No third-party packages, wallet, or RPC endpoint are required. When `eth-utils`, `eth-abi`, and `eth-account` are installed in the active environment, the script also cross-checks live `eth_utils.is_hex(27)`, `eth_abi.encode(["bytes"], ...)`, and `Account.recover_message(...)`.

```sh
python3 repro.py
```

| Conversion path for `bytes` ABI input | Short `MessageSignature(v=27, r=b"\x01", s=b"\x02")` | Full `"Hello Apes!"` ECDSA signature | 65-byte `RSV` layout check (full vector) |
| :--- | :--- | :--- | :--- |
| **1. Baseline [`ff2abfa1`](https://github.com/ApeWorX/ape/blob/ff2abfa1c61d2ab08aeef359d1680317ddc4ffd2/src/ape/managers/converters.py#L71-L80)**: `convert(sig, bytes)` | `ConversionError` (+ `TypeError` log on `is_hex(27)`) | `ConversionError` (+ `TypeError` log on `is_hex(27)`) | Blocked before ABI encoding |
| **2. Naive 1B-`v` + `(v, r, s)` iterable join** | `0x1b0102` (**3 B**, unpadded `VRS`) | `0x1b14a186…e931db` (65 B, **`VRS`**) | Rejects (`byte[64]` is `s[-1] = 0xdb` / `219`) |
| **3. Explicit `VRS`**: `convert(sig.encode_vrs(), bytes)` | `0x1b000000…000002` (65 B, `VRS`) | `0x1b14a186…e931db` (65 B, `VRS`) | Rejects on `RSV` layout; valid opt-in for `VRS` contracts |
| **4. Patch [`fe13920d`](https://github.com/ApeWorX/ape/blob/fe13920d9dccf383eefb41f53583757d41344e52/src/ape/managers/converters.py#L72-L77)**: `convert(sig, bytes)` | `0x00000000…00021b` (**65 B**, padded `RSV`) | `0x14a1867d…31db1b` (**65 B**, `RSV`) | **`OK`** (65 B, `byte[64] v=27`; signer recovery verified when `eth-account` is installed) |

## Why `HexIterableConverter` collided with `MessageSignature`

1. **`MessageSignature` is not a `bytes` (or `tuple`) subclass:** [`_Signature`](https://github.com/ApeWorX/ape/blob/ff2abfa1c61d2ab08aeef359d1680317ddc4ffd2/src/ape/types/signatures.py#L83-L135) is a frozen Pydantic `@dataclass` subclassing `BaseSignature`. When [`Ethereum.encode_calldata`](https://github.com/ApeWorX/ape/blob/ff2abfa1c61d2ab08aeef359d1680317ddc4ffd2/src/ape_ethereum/ecosystem.py#L742-L752) maps ABI `bytes` to Python `bytes` (`L731-732`) and calls `conversion_manager.convert(arguments, python_types)` (`L750`), `isinstance(sig, bytes)` is `False`.
2. **`__iter__` triggers `HexIterableConverter`:** After `HexConverter` declines the object, [`HexIterableConverter.is_convertible`](https://github.com/ApeWorX/ape/blob/ff2abfa1c61d2ab08aeef359d1680317ddc4ffd2/src/ape/managers/converters.py#L76-L77) checks:
   ```python
   isinstance(value, Iterable) and all(isinstance(v, bytes) or is_hex(v) for v in value)
   ```
   Because `_Signature.__iter__` (`signatures.py` `L100-104`) yields `(self.v, self.r, self.s)`, `isinstance(sig, Iterable)` is `True`. The first yielded item is `self.v` (`int`, e.g. `27`), and `eth_utils.is_hex(27)` raises `TypeError: is_hex requires text typed arguments. Got: 27`. [`_convert_using_converter_apis`](https://github.com/ApeWorX/ape/blob/ff2abfa1c61d2ab08aeef359d1680317ddc4ffd2/src/ape/managers/converters.py#L386-L415) catches that exception at `L390`, logs an `ERROR` at `L395`, and raises `ConversionError` at `L415`.
3. **Why iteration order cannot define binary serialization:** In [Issue #2601](https://github.com/ApeWorX/ape/issues/2601), the initial specification suggested `sig.to_vrs()` (`2025-05-01`) before the author noted in a [follow-up comment](https://github.com/ApeWorX/ape/issues/2601#issuecomment-2855764942) (`2025-05-06`) that their contract actually needed `RSV`. Iterating `(v, r, s)` neither matches `bytes(sig)` (`RSV`) nor pads short `r` / `s` byte strings to 32 bytes (`_left_pad_bytes` in `signatures.py` `L67-68`, `L130-131`).

## What PR #2905 changes—and explicit boundaries

- **Dedicated converter before `HexIterableConverter`:** [`MessageSignatureConverter`](https://github.com/ApeWorX/ape/blob/fe13920d9dccf383eefb41f53583757d41344e52/src/ape/managers/converters.py#L72-L77) checks `isinstance(value, MessageSignature)` and returns `bytes(value)`. Registering it [between `HexConverter` and `HexIterableConverter`](https://github.com/ApeWorX/ape/blob/fe13920d9dccf383eefb41f53583757d41344e52/src/ape/managers/converters.py#L293-L298) avoids the `is_hex(v)` `TypeError` log and runs ahead of plugin converters (`L310-320`).
- **Explicit `VRS` opt-in preserved:** Calling `contract.method(sig.encode_vrs())` passes an already-encoded 65-byte `bytes` object, which short-circuits at `self.is_type(value, to_type)` (where `to_type is bytes`, `converters.py` `L388-390`). No global `RSV`/`VRS` config flag or contract-side byte-order auto-detection is added.
- **Dynamic `bytes` (not fixed `bytes32`) and `MessageSignature` only:** A 65-byte ECDSA signature fits dynamic ABI `bytes` (Solidity `bytes`, Vyper `Bytes[N]` with `N >= 65`); fixed `bytes1..bytes32` ABI types reject 65-byte values with `ValueOutOfBounds` during `eth_abi.encode`. Sibling [`TransactionSignature`](https://github.com/ApeWorX/ape/blob/ff2abfa1c61d2ab08aeef359d1680317ddc4ffd2/src/ape/types/signatures.py#L158-L161) is outside `MessageSignatureConverter` under built-in converters.
- **What the upstream functional test verifies:** [`test_message_signature_as_calldata`](https://github.com/ApeWorX/ape/blob/fe13920d9dccf383eefb41f53583757d41344e52/tests/functional/test_signatures.py#L60-L69) submits a transaction with `signature` to [`SolidityContract.functionWithCalldata(bytes)`](https://github.com/ApeWorX/ape/blob/fe13920d9dccf383eefb41f53583757d41344e52/tests/functional/data/contracts/SolidityContract.sol#L311-L313) and [`VyperContract.functionWithCalldata(Bytes[1_024])`](https://github.com/ApeWorX/ape/blob/fe13920d9dccf383eefb41f53583757d41344e52/tests/functional/data/contracts/VyperContract.vy#L290-L292) and checks that decoding `receipt.data` yields `signature.encode_rsv()`. Explicit `VRS` is checked separately through a local `encode_input` / `decode_input` round-trip. Neither fixture performs on-chain signature recovery.

## Running the upstream Ape test suite

In an `ApeWorX/ape` checkout at [`fe13920d9dccf383eefb41f53583757d41344e52`](https://github.com/ApeWorX/ape/commit/fe13920d9dccf383eefb41f53583757d41344e52) with test dependencies installed:

```sh
ape test tests/functional/test_signatures.py
```

## Provenance and scope

- **Upstream status:** [ApeWorX/ape#2905](https://github.com/ApeWorX/ape/pull/2905) by `chenhw769` is **Open** (opened `2026-12-29`, unmerged as of `2027-01-02`; GitHub Actions workflows await maintainer approval `action_required`). It includes **fix + regression tests + user-guide docs** (`+34 / −0` across `src/ape/managers/converters.py`, `tests/functional/test_signatures.py`, and `docs/userguides/accounts.md`).
- **Verified locally (`2027-01-02`):** Standalone `repro.py` across Python `3.10+` (`3.10`, `3.11`, `3.12.14` with `eth-utils 6.0.0`, `eth-abi 6.0.0`, `eth-account 0.14.0`, and `3.14.7` stdlib); in Step `2.1` local testing, running `head_test_signatures.py` against base `ff2abfa1` vs head `fe13920d` recorded `4 passed, 3 failed` on base and `7 passed` on head (`solc 0.8.39`, `Vyper 0.4.3`, local Py-EVM).
- **From PR author record (not re-run in this standalone repo):** 638 selected functional tests on Python 3.10 and 3.12, plus a local Anvil EIP-712 Solidity reader check for `RSV` and explicit `VRS`.
