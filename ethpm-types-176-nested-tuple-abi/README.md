# Why `.selector` looks right when nested tuple ABI inputs are shredded

Passing a human-readable Solidity signature where a nested tuple is followed by another outer tuple member (such as `((address,uint256),uint256)`) into `EventABI.from_signature` or `MethodABI.from_signature` triggers a subtle parser trap on `ethpm-types` baseline [`5429f7a`](https://github.com/ApeWorX/ethpm-types/blob/5429f7a2d483d91b955f0b352c9081a06563baf6/ethpm_types/utils.py#L160-L166):

```python
from ethpm_types import EventABI

event = EventABI.from_signature(
    "Settled(((address,uint256),uint256) indexed order, bytes32 salt)"
)
```

- **Check `event.selector` alone:** `"Settled(((address,uint256),uint256),bytes32)"` (hashing to `topic[0] = 0xb400bfa4…`) — **100% identical to Solidity.**
- **Inspect `event.inputs`, then filter by `order` via `event.encode_topics({"order": ...})`:** `event.inputs` returns **3 inputs instead of 2** (`['((address,uint256)', 'uint256)', 'bytes32']`, two of which have malformed types), and `encode_topics` raises `eth_abi.exceptions.ParseError` on `'uint256)'`.

[ApeWorX/ethpm-types PR #176](https://github.com/ApeWorX/ethpm-types/pull/176) (**Open**, submitted `2026-12-20`, approved by maintainer `fubuloubu` on `2026-12-23`, auto-merge pending CI rerun) fixes `_parse_signature_inputs` by tracking parenthesis depth until the outer tuple closes.

## Quick run (zero dependencies)

Run [repro.py](./repro.py) with Python 3.10+. No third-party packages, wallet, or RPC endpoint are required (includes pure-Python Keccak-256 to verify exact `topic[0]`, indexed struct `topic[1]`, and 4-byte method selector). The script reproduces the verbatim input parsers and models topic encoding for this example (its standard-library parenthesis check raises `ValueError`; when `eth-abi` is installed in the active environment, a separate grammar check also verifies the real `eth_abi.exceptions.ParseError` behavior).

```sh
python3 repro.py
```

| Signature passed to `from_signature` | Check | Baseline [`5429f7a`](https://github.com/ApeWorX/ethpm-types/blob/5429f7a2d483d91b955f0b352c9081a06563baf6/ethpm_types/utils.py#L160-L166) | Patch [`0e51a6b`](https://github.com/ApeWorX/ethpm-types/blob/0e51a6b4dba24b596f7e09134615d9fc0aa170e5/ethpm_types/utils.py#L160-L170) |
| :--- | :--- | :--- | :--- |
| `Settled(((address,uint256),uint256) indexed order, bytes32 salt)` | `.selector` & `topic[0]` | `Settled(((address,uint256),uint256),bytes32)` (`0xb400bfa4…`) | `Settled(((address,uint256),uint256),bytes32)` (`0xb400bfa4…`) |
| `Settled(((address,uint256),uint256) indexed order, bytes32 salt)` | `[i.type for i in inputs]` | `['((address,uint256)', 'uint256)', 'bytes32']` (3 inputs!) | `['((address,uint256),uint256)', 'bytes32']` (2 inputs) |
| `Settled(((address,uint256),uint256) indexed order, bytes32 salt)` | `encode_topics({"order": (("0x…01", 2), 3)})` | **`ParseError` at `')'` in `'uint256)'`** | `[0xb400bfa4…, 0x6e0c6279…]` |
| `submit(((address,uint256),uint256)[] orders, bytes32 salt)` | `.selector` & 4-byte method selector | `submit(((address,uint256),uint256)[],bytes32)` (`0xa8a51b3a`) | `submit(((address,uint256),uint256)[],bytes32)` (`0xa8a51b3a`) |
| `submit(((address,uint256),uint256)[] orders, bytes32 salt)` | `[(i.type, i.name) for i in inputs]` | `[('((address,uint256)', ''), ('uint256)[]', 'orders'), ('bytes32', 'salt')]` | `[('((address,uint256),uint256)[]', 'orders'), ('bytes32', 'salt')]` |

## Why `.selector` hid the bug (the comma-rejoin mirage)

1. **Premature tuple close (`utils.py` L160–166 on `5429f7a`):** Upon seeing `(`, `_parse_signature_inputs` previously looped `while end_tuple != ")"`. On `((address,uint256),uint256)`, it exited right after the **inner** `)` of `(address,uint256)`.
2. **Outer tuple comma misread as parameter separator:** The very next character in `characters` was the outer tuple's `,`. The top-level loop treated it as an input separator, emitting broken fragment #1 `type='((address,uint256)'` (`indexed=False`, `name=''`) and turning the remainder `uint256) indexed order` into broken fragment #2 `type='uint256)'` (`indexed=True`, `name='order'`).
3. **Why `.selector` still matched Solidity:** Both [`MethodABI.selector`](https://github.com/ApeWorX/ethpm-types/blob/0e51a6b4dba24b596f7e09134615d9fc0aa170e5/ethpm_types/abi.py#L311-L318) and [`EventABI.selector`](https://github.com/ApeWorX/ethpm-types/blob/0e51a6b4dba24b596f7e09134615d9fc0aa170e5/ethpm_types/abi.py#L373-L380) compute `",".join(i.canonical_type for i in self.inputs)`. Joining `'((address,uint256)'` and `'uint256)'` with `","` stitched the torn pieces right back into `'((address,uint256),uint256)'`!
4. **Why downstream encoding explodes:** [`EventABI.encode_topics`](https://github.com/ApeWorX/ethpm-types/blob/0e51a6b4dba24b596f7e09134615d9fc0aa170e5/ethpm_types/abi.py#L401-L430) looks up `order` by name, finds `ipt.canonical_type == "uint256)"`, and passes it to [`encode_topic_value`](https://github.com/ApeWorX/ethpm-types/blob/0e51a6b4dba24b596f7e09134615d9fc0aa170e5/ethpm_types/abi.py#L454-L462), where `eth_abi.grammar.parse("uint256)")` raises `ParseError`.

## What PR #176 changes—and explicit boundaries

- **Parenthesis depth tracking for inputs:** [`_parse_signature_inputs`](https://github.com/ApeWorX/ethpm-types/blob/0e51a6b4dba24b596f7e09134615d9fc0aa170e5/ethpm_types/utils.py#L160-L170) initializes `depth = 1` on `"("`, increments on `"("`, and decrements on `")"` until `depth == 0`. Trailing array dimensions (`[]`, `[2][3]`), `indexed`, parameter names, and subsequent inputs flow through the existing parser branches unchanged.
- **Return types (` -> ...`) are separate:** [`parse_signature`](https://github.com/ApeWorX/ethpm-types/blob/0e51a6b4dba24b596f7e09134615d9fc0aa170e5/ethpm_types/utils.py#L116-L118) still splits `" -> "` return types via `outputs_maybe.strip("()").split(",")`. PR #176 only modifies input parsing (`MethodABI.from_signature` and `EventABI.from_signature`).
- **Compact tuple type syntax:** These examples use compact canonical tuple types without internal spaces or field names (`((address,uint256),uint256)`). `from_signature` stores the tuple text verbatim in flat `ABIType.type` (`components=None`) without stripping internal spaces/names or running `eth_abi.grammar.parse` upfront.

## Running the upstream `ethpm-types` regression tests

In an `ApeWorX/ethpm-types` checkout at [`0e51a6b4dba24b596f7e09134615d9fc0aa170e5`](https://github.com/ApeWorX/ethpm-types/commit/0e51a6b4dba24b596f7e09134615d9fc0aa170e5) with the project dependencies and the `test` dependency group installed (including `pytest-cov`):

```sh
pytest --no-cov tests/test_abi.py -k nested_tuple
```

Regression tests added in `tests/test_abi.py`:
- `TestEventABI::test_from_signature_with_indexed_nested_tuple` ([L220–L230](https://github.com/ApeWorX/ethpm-types/blob/0e51a6b4dba24b596f7e09134615d9fc0aa170e5/tests/test_abi.py#L220-L230))
- `TestMethodABI::test_from_signature_with_nested_tuple_array` ([L638–L645](https://github.com/ApeWorX/ethpm-types/blob/0e51a6b4dba24b596f7e09134615d9fc0aa170e5/tests/test_abi.py#L638-L645))

## Provenance and scope

- **Upstream status:** [ApeWorX/ethpm-types#176](https://github.com/ApeWorX/ethpm-types/pull/176) by `chenhw769` is **Open** as of `2027-01-02` (opened `2026-12-20`, approved by `fubuloubu` on `2026-12-23`, auto-merge enabled pending rerun of two cancelled macOS CI jobs). Bug fix + regression tests across 2 files (`+30 / −5`: `ethpm_types/utils.py` `+9 / −5`, `tests/test_abi.py` `+21 / −0`), no docs or public API changes.
- **Verified locally in this audit:** macOS arm64, CPython `3.12.14`, `pytest 8.4.2`, `eth-abi 6.0.0`, `eth-utils 6.0.0`, `pydantic 2.14.4`, `eth-pydantic-types 0.2.10` (`98 passed` in `tests/test_abi.py` on `0e51a6b`; both `nested_tuple` tests fail on base `5429f7a`).
- **Not re-run in this audit:** Live Anvil + `solc 0.8.30` event emission comparison and full 265-test matrix across Python 3.10/3.12/3.14 (recorded from original PR submission notes, not re-executed here); unbalanced/malformed input strings without matching closing parentheses are outside PR #176's scope.
