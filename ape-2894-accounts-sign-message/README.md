# EIP-191 Plain-Text CLI Signing: Why Byte Mismatches Silently Recover Wrong Addresses

This offline demo signs three plain-text messages using the same public test key (`0x00…01` → signer `0x7E5F4552091A69125d5DfCb7b8C2659029395Bdf`):

- `"0x1234"` — hex-looking string (`6` characters, `6` ASCII bytes)
- `"你好🐒"` — multi-byte UTF-8 text (`3` characters, `10` UTF-8 bytes)
- `"hello ape"` — standard ASCII phrase (`9` characters, `9` ASCII bytes)

When the verifier matches EIP-191 (`0x45`, `encode_defunct(text=...)`) on the exact UTF-8 byte sequence, consumes the 65-byte `r || s || v` (`RSV`) output, and compares the recovered address against the expected signer, all three match `0x7E5F4552091A69125d5DfCb7b8C2659029395Bdf`.

Change one byte-framing assumption on the verifier side—auto-decoding `"0x1234"` as 2 raw hex bytes, writing the character count (`3`) instead of the UTF-8 byte length (`10`) in the EIP-191 prefix, or letting `echo` append a trailing `\n`—and **address recovery does not raise in these three cases**. Because the `(v, r, s)` signature tuple itself is valid on secp256k1, hashing a different preimage typically recovers an unrelated Ethereum address:

| CLI input (`ape accounts sign <MESSAGE>`) | Chars / UTF-8 bytes | EIP-191 preimage (`\x19Ethereum Signed Message:\n<len><body>`) | Exact UTF-8 recovery | Common verifier mismatch | Silent wrong recovered address |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `"0x1234"` *(PR #2894 test)* | `6` / `6 B` | `...\n6` + `307831323334` | `0x7E5F…5Bdf` | Auto-decoded as `hexstr="0x1234"` (`...\n2` + `1234`) | **`0x6D1139f329333a3b428270d1FF955C51F08dFEBF`** |
| `"你好🐒"` *(extra UTF-8 check)* | `3` / `10 B` | `...\n10` + `e4bda0e5a5bdf09f9092` | `0x7E5F…5Bdf` | Prefix uses `len(message) == 3` (`...\n3` + 10 UTF-8 B) | **`0x247DcAAeC9Bec9dCD08eB75a126Bb560060033Fa`** |
| `"hello ape"` *(PR #2894 test)* | `9` / `9 B` | `...\n9` + `68656c6c6f20617065` | `0x7E5F…5Bdf` | Verified against piped `"hello ape\n"` (`...\n10` + 10 B) | **`0xC99474Dc05a2F15e123c77d5503BEcc31A62341d`** |

[ApeWorX/ape PR #2894](https://github.com/ApeWorX/ape/pull/2894) (**Open**, approved by `fubuloubu` on `2026-12-30` and unmerged as of `2027-01-02`, `Refs #2573`) proposes adding `ape accounts sign <MESSAGE> [--account <ALIAS>]` for plain-text messages, printing `0x`-prefixed 65-byte `RSV` for Ethereum accounts and exiting non-zero with no signature output when signing returns `None`.

## Quick run (zero dependencies)

Run [repro.py](./repro.py) with Python 3.10+ (works under both `python3` and `python3 -O`). No third-party packages, RPC endpoint, or wallet funds are required. If `eth-account` and `eth-utils` are installed in the active environment, the script also cross-checks all six digests, all three signatures, and all six recovery results against `eth_account.Account` and `encode_defunct`.

```sh
python3 repro.py
```

*(From the root of `web3-dev-notes`: `python3 ape-2894-accounts-sign-message/repro.py`.)*

## Two contracts behind `ape accounts sign`

### 1. Input byte framing on the plain-text CLI path: UTF-8 byte length, no `0x` hex auto-decoding

Under [EIP-191](https://eips.ethereum.org/EIPS/eip-191) version `0x45` (`personal_sign`), Ape's built-in `KeyfileAccount` and `ApeSigner` pass Python `str` values through [`encode_defunct(text=msg)`](https://github.com/ApeWorX/ape/blob/29b7a7e8cff33f6e87118e9e7bac5e0cd10d967f/src/ape_accounts/accounts.py#L550-L552) (and [`ApeSigner.sign_message`](https://github.com/ApeWorX/ape/blob/29b7a7e8cff33f6e87118e9e7bac5e0cd10d967f/src/ape_accounts/accounts.py#L131-L132)):

```python
body = message.encode("utf-8")
digest = keccak256(b"\x19Ethereum Signed Message:\n" + str(len(body)).encode("ascii") + body)
```

- The leading `0x19` ensures that the complete signed data is not a single valid RLP object, preventing collisions with RLP-encoded Ethereum transactions.
- The decimal length in the header is `len(message.encode("utf-8"))`, not `len(message)`.
- Click delivers the CLI argument `MESSAGE` as a `str`, so `"0x1234"` stays a 6-byte ASCII string rather than being parsed as 2 raw bytes or a raw 32-byte digest.

### 2. Output & failure behavior: `(v, r, s)` in Python vs. 65-byte `RSV` on stdout

In [`ape/types/signatures.py`](https://github.com/ApeWorX/ape/blob/29b7a7e8cff33f6e87118e9e7bac5e0cd10d967f/src/ape/types/signatures.py#L83-L140), `_Signature` stores and iterates fields in **`(v, r, s)` (`VRS`)** order (`v, r, s = signature`), while `__bytes__()` delegates to [`encode_rsv()`](https://github.com/ApeWorX/ape/blob/29b7a7e8cff33f6e87118e9e7bac5e0cd10d967f/src/ape/types/signatures.py#L130-L134):

```python
_left_pad_bytes(self.r, 32) + _left_pad_bytes(self.s, 32) + to_bytes(self.v)
```

- [`sign`](https://github.com/ApeWorX/ape/blob/29b7a7e8cff33f6e87118e9e7bac5e0cd10d967f/src/ape_accounts/_cli.py#L194-L204) echoes `to_hex(bytes(signature))` (`0x` + 130 lowercase hex characters for Ethereum message signatures). For the `"hello ape"` signature, interpreting `encode_vrs()` bytes (`0x1b2995a5…c69777`) as `RSV` misaligns all three fields: `eth-account 0.14.0` raises `BadSignature`, while `repro.py`'s minimal `recover_from_rsv` rejects the trailing `0x77` (`119`) with `ValueError`.
- When [`account.sign_message(message)`](https://github.com/ApeWorX/ape/blob/29b7a7e8cff33f6e87118e9e7bac5e0cd10d967f/src/ape_accounts/accounts.py#L394-L403) returns `None` (for example when declining the confirmation prompt with `n`, or if a plugin declines/fails to sign), `cli_ctx.abort("The message was not signed.")` exits with status code `1` without reaching `click.echo(to_hex(bytes(signature)))`. Because interactive prompts and error logs may still write to terminal output beforehand, shell callers must check the exit status and validate the extracted signature format.

## Pinned upstream evidence (`ApeWorX/ape#2894`)

- **CLI command (`+13` diff lines):** [`src/ape_accounts/_cli.py` L194–204](https://github.com/ApeWorX/ape/blob/29b7a7e8cff33f6e87118e9e7bac5e0cd10d967f/src/ape_accounts/_cli.py#L194-L204) (against base [`ff2abfa1`](https://github.com/ApeWorX/ape/blob/ff2abfa1c61d2ab08aeef359d1680317ddc4ffd2/src/ape_accounts/_cli.py#L189-L197)), reusing [`account_option()`](https://github.com/ApeWorX/ape/blob/29b7a7e8cff33f6e87118e9e7bac5e0cd10d967f/src/ape/cli/options.py#L420-L443) for `--account <alias>` and account-selector fallback.
- **Integration tests (`+40` lines):** [`tests/integration/cli/test_accounts.py` L187–223](https://github.com/ApeWorX/ape/blob/29b7a7e8cff33f6e87118e9e7bac5e0cd10d967f/tests/integration/cli/test_accounts.py#L187-L223) (`test_sign`, `test_sign_prompts_for_account` with `"0x1234"`, and `test_sign_declined`).
- **User guide (`+11 / −2` lines):** [`docs/userguides/accounts.md` L269–289](https://github.com/ApeWorX/ape/blob/29b7a7e8cff33f6e87118e9e7bac5e0cd10d967f/docs/userguides/accounts.md#L269-L289).

In an `ApeWorX/ape` checkout at [`29b7a7e8cff33f6e87118e9e7bac5e0cd10d967f`](https://github.com/ApeWorX/ape/commit/29b7a7e8cff33f6e87118e9e7bac5e0cd10d967f):

```sh
ape test tests/integration/cli/test_accounts.py -k test_sign
```

## Scope boundaries (`Refs #2573`)

- **Plain text only:** [Issue #2573](https://github.com/ApeWorX/ape/issues/2573) also sketched `--hash`, `--eip712`, and `--transaction`. As agreed with maintainer `fubuloubu` in [#2573 (comment)](https://github.com/ApeWorX/ape/issues/2573#issuecomment-7977032946), PR #2894 implements plain-text signing only (`Refs #2573`); `--hash`, `--eip712`, and `--transaction` are unrecognized options (`No such option`, exit code `2`), though literal strings remain signable as plain text.
- **Plugin delegation:** Confirmation prompts and `bytes(signature)` formatting belong to the selected `AccountAPI` plugin; 65-byte `0x`-prefixed `RSV` applies to Ethereum account implementations using `MessageSignature`.
- **Upstream test coverage vs. supplementary cases:** `"hello ape"`, `"0x1234"`, account-picker selection, and declined confirmation are covered directly in PR #2894's integration tests; the multi-byte UTF-8 (`"你好🐒"`) and trailing-newline (`"hello ape\n"`) comparisons in `repro.py` are supplementary demonstrations of the underlying `encode_defunct(text=...)` path.
- **PR status:** As of `2027-01-02`, [ApeWorX/ape#2894](https://github.com/ApeWorX/ape/pull/2894) by `chenhw769` (opened `2026-12-23`, approved by `fubuloubu` on `2026-12-30` with auto-squash enabled) is **Open and unmerged**. Verified locally on CPython `3.12.14` with `eth-account 0.14.0`, `eth-utils 6.0.0`, and `Click 8.1.8`.
