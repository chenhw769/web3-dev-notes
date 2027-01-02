# Why `0x1234` and `"0x1234"` pad on opposite sides in `eth-pydantic-types`

Validate the exact same two-byte value (`0x1234`) against 20-byte Pydantic fields in [`eth-pydantic-types`](https://github.com/ApeWorX/eth-pydantic-types):

- Pass the Python non-negative integer `0x1234` into `HexStr20` or `HexBytes20` → **left-padded** (`0x0000…00001234`)
- Pass the hex string `"0x1234"` (or `b"\x12\x34"`) into `HexStr20` or `HexBytes20` → **right-padded** (`0x12340000…0000`)
- Pass `"0x1234"` into `Address` (which subclasses `HexStr20`) → **left-padded** and converted to EIP-55 checksum format (`0x0000…00001234`)

JSON has no hexadecimal integer literal (only decimal numbers), so Ethereum JSON-RPC encodes quantities and byte data as `"0x…"`-prefixed strings ([EIP-1474](https://eips.ethereum.org/EIPS/eip-1474)), while agent tool inputs depend on their declared schema. Feeding a `"0x…"` hex quantity string into `HexBytesN` or `HexStrN` instead of `HexInt` or `Address` shifts non-zero bytes toward the most-significant end on short non-zero inputs.

[ApeWorX/eth-pydantic-types PR #47](https://github.com/ApeWorX/eth-pydantic-types/pull/47) (**Open**, submitted `2026-12-20`, **documentation-only** fix to `README.md`, `+14 / −10`) fixes four upstream `README.md` snippets that crashed on copy-paste (`4/8 → 8/8` runnable blocks under standard Python execution) and turns their broken placeholders into executable assertions for odd-nibble normalization, leading-zero-byte preservation, `HexInt` imports, and `PadDirection.RIGHT` overrides.

## Quick run (zero dependencies)

Run [repro.py](./repro.py) with Python 3.10+ (works under `python3 -O repro.py` as well). No third-party packages, wallet, or RPC endpoint are required. When `eth-pydantic-types` and `pydantic` are installed in the active environment, the script also cross-checks representative cases against live Pydantic `BaseModel` validation.

```sh
python3 repro.py
```

| Pydantic field type | Python input (non-negative ints / short hex) | Default `PadDirection` | Validated output |
| :--- | :--- | :--- | :--- |
| `HexStr20` / `HexBytes20` | `0x1234` (`int`) | `LEFT` | `"0x"` + `"00" * 18` + `"1234"` |
| `HexStr20` / `HexBytes20` | `"0x1234"` (`str`) or `b"\x12\x34"` (`bytes`) | `RIGHT` | `"0x1234"` + `"00" * 18` |
| `Address` (subclasses `HexStr20`) | `"0x1234"` (`str`), `b"\x12\x34"`, or `0x1234` | `LEFT` (forced) | `"0x"` + `"00" * 18` + `"1234"` (EIP-55 format) |
| `HexStr20` + `@field_validator("my_str", mode="before")` | `0x1234` (`int`, `pad=PadDirection.RIGHT`) | `RIGHT` (overridden) | `"0x1234"` + `"00" * 18` |
| `HexStr` (unsized) | `"0x123"` (`str`, 3 hex chars) | Nibble-align only | `"0x0123"` (`2` bytes) |
| `HexStr32` / `HexBytes32` | `"0x000123"` (`str`, 3 bytes w/ leading `0x00`) | `RIGHT` (keeps `0x00`) | `"0x000123"` + `"00" * 29` (`32` bytes) |
| `HexInt` (`eth_pydantic_types.hex`) | `"0x123"` or `"0x000123"` (`str`) | Integer parse | `291` (`int`; `model_dump()` → `"0x123"`) |

## Two conceptual coercion rules under the hood

In code, the validator selects the default `PadDirection` from the original Python input type before converting and sizing the value. Conceptually, two rules determine the final bytes (shown below for non-negative integers and short hex/byte inputs; note that Python `bool` subclasses `int`):

1. **Rule 1 — Nibble alignment & short leading-zero preservation:**
   - On the `HexStr` string path, [`validate_hex_str`](https://github.com/ApeWorX/eth-pydantic-types/blob/8d6cd37fac7a03ff67a16b1eecec84a74440c623/eth_pydantic_types/utils.py#L105-L114) lowercases the hex body and prepends a single `"0"` when the nibble count is odd (`"0x123"` → `"0x0123"`), while `HexBytes` delegates byte parsing to `hexbytes`.
   - [`_coerce_hexstr_size`](https://github.com/ApeWorX/eth-pydantic-types/blob/8d6cd37fac7a03ff67a16b1eecec84a74440c623/eth_pydantic_types/utils.py#L68-L89) and [`_coerce_hexbytes_size`](https://github.com/ApeWorX/eth-pydantic-types/blob/8d6cd37fac7a03ff67a16b1eecec84a74440c623/eth_pydantic_types/utils.py#L92-L102) strip leading zeroes **only** when the input exceeds the target length (`val.lstrip("0") if len(val) > length else val` / `val.lstrip(b"\x00")`, fixed in `v0.2.8` / `#43`). A short 3-byte input `"0x000123"` into `HexStr32` therefore retains its leading `00` byte and receives `29` trailing zero bytes.
2. **Rule 2 — Input-type branch (`int` vs. `str` / `bytes`):**
   - [`BoundHexStr.__eth_pydantic_validate__`](https://github.com/ApeWorX/eth-pydantic-types/blob/8d6cd37fac7a03ff67a16b1eecec84a74440c623/eth_pydantic_types/hex/str.py#L104-L115) and [`HexBytes.__eth_pydantic_validate__`](https://github.com/ApeWorX/eth-pydantic-types/blob/8d6cd37fac7a03ff67a16b1eecec84a74440c623/eth_pydantic_types/hex/bytes.py#L45-L54) (sized by `BoundHexBytes.validate_size`) select `PadDirection.LEFT if isinstance(value, int) else PadDirection.RIGHT` whenever `pad=` is not explicitly passed—matching the right-padding direction used when widening Solidity fixed-size byte arrays, while left-padding Python integers.
   - [`Address.__eth_pydantic_validate__`](https://github.com/ApeWorX/eth-pydantic-types/blob/8d6cd37fac7a03ff67a16b1eecec84a74440c623/eth_pydantic_types/address.py#L49-L53) overrides its `HexStr20` parent with `pad=PadDirection.LEFT` before converting to EIP-55 checksum format via `to_checksum_address`.

## What PR #47 fixes—and explicit scope boundaries

- **Documentation-only scope (`README.md`, `+14 / −10`, zero runtime changes):**
  - Replaces broken `data.nonce` / `data.gas` assertions (`AttributeError`) on `TransactionData(hash_any_size="0x123", sized_hash="0x000123")` with exact assertions on `"0x0123"`, `"0x000123" + "00" * 29`, and the corresponding byte sequences ([`README.md` L17–47](https://github.com/ApeWorX/eth-pydantic-types/blob/efae60dca642229840312e55703fada160ef023c/README.md#L17-L47)).
  - Fixes `from eth_pydantic_types import HexInt` (`ImportError`, because [`_main.py`](https://github.com/ApeWorX/eth-pydantic-types/blob/8d6cd37fac7a03ff67a16b1eecec84a74440c623/eth_pydantic_types/_main.py#L14-L26) omits `HexInt` from top-level exports) to `from eth_pydantic_types.hex import HexInt` ([`README.md` L58](https://github.com/ApeWorX/eth-pydantic-types/blob/efae60dca642229840312e55703fada160ef023c/README.md#L58)).
  - Fixes `from eth_pydantic_types.utils import Pad` (`ImportError`) to [`PadDirection`](https://github.com/ApeWorX/eth-pydantic-types/blob/8d6cd37fac7a03ff67a16b1eecec84a74440c623/eth_pydantic_types/utils.py#L11-L13) and adds runnable assertions showing `0x1234` overridden with `PadDirection.RIGHT` ([`README.md` L165–189](https://github.com/ApeWorX/eth-pydantic-types/blob/efae60dca642229840312e55703fada160ef023c/README.md#L165-L189)).
- **Boundary 1 — Validator logic vs. ordinary constructors:** Fixed-size padding is performed by the type's validation logic (triggered via Pydantic `BaseModel` fields, `TypeAdapter`, or explicit validator calls such as `__eth_pydantic_validate__` / `validate_size`). Ordinary Python construction like `HexBytes20(0x1234)` or `HexStr20("0x1234")` bypasses that validation and returns an unpadded 2-byte `HexBytes` or 6-character `str`.
- **Boundary 2 — Field byte `size` & oversized 32-byte ABI topics:** `HexBytes20` pads to `20` bytes (its declared `size`), not a 32-byte ABI calldata slot. Furthermore, when an oversized 32-byte indexed-address ABI topic (`"0x" + "00"*12 + addr_20b`) is passed as a hex `str` or `bytes` under default right-padding, `len(val) > length` strips all leading zeros (values still exceeding 20 bytes after stripping fail validation; exact 20-byte inputs are preserved). If a non-zero 20-byte address has at least one full leading `0x00` byte (two or more leading zero nibbles, e.g. `0x00ab58…`), `Address` restores `00` on the left (`0x00ab58…`), whereas `HexStr20` / `HexBytes20` pads `00` on the **right** (`0xab58…00`). Prefer `Address` when the field represents an EVM account.

## Provenance and verification

- **Upstream PR:** [ApeWorX/eth-pydantic-types#47](https://github.com/ApeWorX/eth-pydantic-types/pull/47) by `chenhw769` — **Open** as of `2027-01-02` (opened `2026-12-20`, unmerged; head [`efae60d`](https://github.com/ApeWorX/eth-pydantic-types/commit/efae60dca642229840312e55703fada160ef023c) on base [`8d6cd37`](https://github.com/ApeWorX/eth-pydantic-types/commit/8d6cd37fac7a03ff67a16b1eecec84a74440c623)).
- **Verified locally:** CPython `3.12.14`, `eth-pydantic-types 0.2.10` (`v0.2.10-2-gefae60d`), `pydantic 2.14.4`, `hexbytes 2.0.0`, `eth-utils 6.0.0`; all `8/8` fenced README Python blocks pass in isolated namespaces (`4/8` on base `8d6cd37` under standard non-`-O` execution), and `pytest -m "not fuzzing"` passes (`97 passed`). (PR description also records verification on Python `3.10` and `3.14`; only `3.12.14` was re-run in this session.)
- **Not verified:** Hypothesis fuzzing suite (`pytest -m fuzzing`) was not re-run in this offline reproduction.
