#!/usr/bin/env python3
"""Minimal offline reproduction for ApeWorX/ape PR #2905 (Refs #2601).

Demonstrates why passing an Ape `MessageSignature` directly to a contract method
taking a dynamic `bytes` parameter (`Solidity` `bytes` / `Vyper` `Bytes[1024]`):
  1. Raised `ConversionError` on baseline `ff2abfa1` (after capturing a `TypeError`
     inside `HexIterableConverter.is_convertible` when checking `is_hex(v)` on
     integer `v=27`), even though `bytes(signature)` already returned 65-byte RSV.
  2. Would produce `VRS` byte order and leave short `r` / `s` values unpadded (`3B`
     instead of `65B`) if `v` were encoded as 1 byte and joined in iteration order.
  3. Encodes to 65-byte left-padded `RSV` (`r || s || v`) in PR #2905 (`fe13920d`)
     by registering `MessageSignatureConverter` ahead of `HexIterableConverter`,
     while keeping explicit `signature.encode_vrs()` as a `bytes` passthrough.

Runs with the Python 3.10+ standard library alone (zero network, wallet, or
third-party packages required). When `eth-utils`, `eth-abi`, and `eth-account`
are installed in the active environment, it also cross-checks live `is_hex(27)`,
`eth_abi.encode(["bytes"], ...)`, and `Account.recover_message(...)`.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
import re

# 4-byte selector for `functionWithCalldata(bytes)` in Ape's Solidity/Vyper test fixtures:
# keccak256("functionWithCalldata(bytes)")[:4] == 0x49b30b48
SELECTOR_FUNCTION_WITH_CALLDATA = bytes.fromhex("49b30b48")

# Deterministic ECDSA vector for `account.sign_message(encode_defunct(text="Hello Apes!"))`
# signed with private key `0x11 * 32` (address `0x19E7E376E7C213B7E7e7e46cc70A5dD086DAff2A`).
HELLO_APES_SIGNER = "0x19E7E376E7C213B7E7e7e46cc70A5dD086DAff2A"
HELLO_APES_V = 27
HELLO_APES_R = bytes.fromhex("14a1867d743b59636de8ae962a6dd35be6b252ca70e2c9aa8b5d4adbd271afea")
HELLO_APES_S = bytes.fromhex("2bdcd51046f2c16227ad84466c208a052ab07080b69dabc48abf6f1766e931db")

_HEX_RE = re.compile(r"^(?:0[xX])?[0-9a-fA-F]*$")


class ConversionError(Exception):
    """Models `ape.exceptions.ConversionError`."""


def _left_pad_bytes(val: bytes, num_bytes: int) -> bytes:
    return b"\x00" * (num_bytes - len(val)) + val if len(val) < num_bytes else val


def _int_to_min_bytes(val: int) -> bytes:
    if val == 0:
        return b"\x00"
    length = (val.bit_length() + 7) // 8
    return val.to_bytes(length, "big")


def stdlib_is_hex(value: object) -> bool:
    """Models `eth_utils.is_hex`: raises `TypeError` on non-text inputs such as `int`."""
    if not isinstance(value, str):
        raise TypeError(f"is_hex requires text typed arguments. Got: {value!r}")
    if value == "":
        return False
    return bool(_HEX_RE.match(value))


@dataclass(frozen=True)
class _Signature:
    """Minimal model of Ape's `_Signature` fields, iteration, and byte encoding."""

    v: int
    r: bytes
    s: bytes

    def __iter__(self) -> Iterator[int | bytes]:
        # Allows Python tuple destructuring (`v, r, s = sig`), yielding VRS order.
        yield self.v
        yield self.r
        yield self.s

    def encode_vrs(self) -> bytes:
        return _int_to_min_bytes(self.v) + _left_pad_bytes(self.r, 32) + _left_pad_bytes(self.s, 32)

    def encode_rsv(self) -> bytes:
        return _left_pad_bytes(self.r, 32) + _left_pad_bytes(self.s, 32) + _int_to_min_bytes(self.v)

    def __bytes__(self) -> bytes:
        return self.encode_rsv()

    def __repr__(self) -> str:
        return f"<{type(self).__name__} v={self.v} r=0x{self.r.hex()} s=0x{self.s.hex()}>"


class MessageSignature(_Signature):
    """Models `ape.types.signatures.MessageSignature`."""


class TransactionSignature(_Signature):
    """Models `ape.types.signatures.TransactionSignature` (sibling subclass, not converted)."""


def abi_encode_dynamic_bytes(payload: bytes) -> bytes:
    """Encodes a single dynamic `bytes` argument per the Solidity ABI specification."""
    offset = (32).to_bytes(32, "big")
    length = len(payload).to_bytes(32, "big")
    padded_len = ((len(payload) + 31) // 32) * 32
    padded_data = payload.ljust(padded_len, b"\x00")
    return offset + length + padded_data


def abi_decode_dynamic_bytes(encoded_args: bytes) -> bytes:
    """Decodes a single canonical dynamic `bytes` payload produced by `abi_encode_dynamic_bytes`."""
    if len(encoded_args) < 64:
        raise ValueError("ABI payload too short for dynamic bytes.")
    offset = int.from_bytes(encoded_args[:32], "big")
    length = int.from_bytes(encoded_args[offset : offset + 32], "big")
    start = offset + 32
    return encoded_args[start : start + length]


def convert_bytes_baseline_ff2abfa1(
    value: object, error_sink: list[str] | None = None
) -> bytes:
    """Models `ConversionManager.convert(value, bytes)` at baseline `ff2abfa1`."""
    errors_logged = error_sink if error_sink is not None else []
    if isinstance(value, bytes):
        return value

    # 1. HexConverter (`converters.py` L31-51)
    if (isinstance(value, str) and stdlib_is_hex(value)) or isinstance(value, (bytes, int)):
        if isinstance(value, int):
            return _int_to_min_bytes(value)
        if isinstance(value, str):
            return bytes.fromhex(value.removeprefix("0x"))
        return value

    # 2. HexIterableConverter (`converters.py` L71-80) wrapped by `_convert_using_converter_apis`
    try:
        convertible = isinstance(value, Iterable) and all(
            isinstance(item, bytes) or stdlib_is_hex(item) for item in value
        )
    except Exception as err:  # noqa: BLE001
        errors_logged.append(
            f"Issue while checking `HexIterableConverter.is_convertible()`: {err}"
        )
        convertible = False

    if convertible and isinstance(value, Iterable):
        return b"".join(
            item if isinstance(item, bytes) else bytes.fromhex(str(item).removeprefix("0x"))
            for item in value
        )

    raise ConversionError(f"No conversion registered to handle '{value}'.")


def convert_bytes_naive_iterable(value: MessageSignature) -> bytes:
    """Hypothetical anti-pattern: encoding `v` as 1B and joining `(v, r, s)` without padding."""
    chunks = [item if isinstance(item, bytes) else _int_to_min_bytes(item) for item in value]
    return b"".join(chunks)


def convert_bytes_patch_fe13920d(
    value: object, error_sink: list[str] | None = None
) -> bytes:
    """Models `ConversionManager.convert(value, bytes)` at PR #2905 (`fe13920d`)."""
    if isinstance(value, bytes):
        return value
    # `MessageSignatureConverter` sits between `HexConverter` and `HexIterableConverter`.
    if isinstance(value, MessageSignature):
        return bytes(value)
    return convert_bytes_baseline_ff2abfa1(value, error_sink=error_sink)


def check_rsv_layout(sig_bytes: bytes) -> str:
    """Checks 65-byte length and whether the final `v` byte is 27 or 28."""
    if len(sig_bytes) != 65:
        return f"REJECT: invalid length {len(sig_bytes)} (expected 65)"
    v_slot = sig_bytes[64]
    if v_slot not in (27, 28):
        return f"REJECT: byte[64] v={v_slot} (0x{v_slot:02x}) not in {{27, 28}}"
    return f"OK: 65B layout, byte[64] v={v_slot} (0x{v_slot:02x})"


def _run_baseline_failure_probe(sig: MessageSignature) -> tuple[str, str]:
    logs: list[str] = []
    try:
        convert_bytes_baseline_ff2abfa1(sig, error_sink=logs)
    except ConversionError as err:
        if len(logs) != 1 or "is_hex requires text typed arguments" not in logs[0]:
            raise RuntimeError(f"Expected logged TypeError on {sig!r}, got {logs!r}")
        return "ConversionError (+ TypeError log)", str(err)
    raise RuntimeError(f"Expected baseline ff2abfa1 to raise ConversionError for {sig!r}")


def try_optional_eth_stack_crosscheck(hello_sig: MessageSignature) -> str:
    try:
        from eth_abi import decode as eth_abi_decode  # type: ignore[import-not-found]
        from eth_abi import encode as eth_abi_encode  # type: ignore[import-not-found]
        from eth_account import Account  # type: ignore[import-not-found]
        from eth_account.messages import encode_defunct  # type: ignore[import-not-found]
        from eth_utils import is_hex as eth_is_hex  # type: ignore[import-not-found]
    except ImportError:
        return "stdlib-only (install `eth-utils eth-abi eth-account` for live library cross-check)"

    # 1. Verify `eth_utils.is_hex(27)` raises TypeError just like our stdlib model
    raised_type_error = False
    try:
        eth_is_hex(27)  # type: ignore[arg-type]
    except TypeError:
        raised_type_error = True
    if not raised_type_error:
        raise RuntimeError("Expected eth_utils.is_hex(27) to raise TypeError")

    # 2. Verify `eth_abi.encode(["bytes"], [rsv])` matches stdlib dynamic bytes calldata
    rsv = bytes(hello_sig)
    live_encoded = eth_abi_encode(["bytes"], [rsv])
    if live_encoded != abi_encode_dynamic_bytes(rsv):
        raise RuntimeError("Mismatch between stdlib ABI encoder and eth_abi.encode")
    (live_decoded,) = eth_abi_decode(["bytes"], live_encoded)
    if live_decoded != rsv:
        raise RuntimeError("eth_abi round-trip decode mismatch")

    # 3. Verify `Account.recover_message` recovers the true signer on RSV, not on VRS
    msg = encode_defunct(text="Hello Apes!")
    recovered_rsv = Account.recover_message(msg, signature=rsv)
    if recovered_rsv != HELLO_APES_SIGNER:
        raise RuntimeError(f"Expected RSV recovery {HELLO_APES_SIGNER}, got {recovered_rsv}")
    vrs = hello_sig.encode_vrs()
    try:
        recovered_vrs = Account.recover_message(msg, signature=vrs)
    except Exception:  # noqa: BLE001
        recovered_vrs = "<raised>"
    if recovered_vrs == HELLO_APES_SIGNER:
        raise RuntimeError("VRS bytes unexpectedly recovered the RSV signer")

    return "verified against live eth_utils + eth_abi + eth_account (RSV recovers true signer)"


def _fmt_hex(data: bytes) -> str:
    if len(data) <= 6:
        return f"0x{data.hex()} ({len(data)}B)"
    return f"0x{data[:4].hex()}…{data[-3:].hex()} ({len(data)}B)"


def main() -> None:
    short_sig = MessageSignature(v=27, r=b"\x01", s=b"\x02")
    hello_sig = MessageSignature(v=HELLO_APES_V, r=HELLO_APES_R, s=HELLO_APES_S)
    tx_sig = TransactionSignature(v=27, r=b"\x01", s=b"\x02")

    engine_note = try_optional_eth_stack_crosscheck(hello_sig)

    # Execute baseline failure probes on BOTH the short vector and full signature
    base_short_cell, baseline_err = _run_baseline_failure_probe(short_sig)
    base_hello_cell, _ = _run_baseline_failure_probe(hello_sig)

    # Verify PR #2905 behavior on short-component signature, full signature, and explicit VRS
    expected_short_rsv = (1).to_bytes(32, "big") + (2).to_bytes(32, "big") + b"\x1b"
    short_logs: list[str] = []
    patched_short = convert_bytes_patch_fe13920d(short_sig, error_sink=short_logs)
    if patched_short != expected_short_rsv or short_logs:
        raise RuntimeError("Short-component RSV conversion failed")

    patched_hello = convert_bytes_patch_fe13920d(hello_sig)
    calldata = SELECTOR_FUNCTION_WITH_CALLDATA + abi_encode_dynamic_bytes(patched_hello)
    if len(calldata) != 164:
        raise RuntimeError(f"Expected 164-byte calldata, got {len(calldata)}")
    if abi_decode_dynamic_bytes(calldata[4:]) != hello_sig.encode_rsv():
        raise RuntimeError("Calldata round-trip decode did not match signature.encode_rsv()")

    explicit_vrs = convert_bytes_patch_fe13920d(hello_sig.encode_vrs())
    if explicit_vrs != hello_sig.encode_vrs():
        raise RuntimeError("Explicit signature.encode_vrs() passthrough failed")

    # Verify `TransactionSignature` remains outside `MessageSignatureConverter` scope
    tx_sig_rejected = False
    try:
        convert_bytes_patch_fe13920d(tx_sig)
    except ConversionError:
        tx_sig_rejected = True
    if not tx_sig_rejected:
        raise RuntimeError("Expected TransactionSignature to remain unconverted")

    naive_short = convert_bytes_naive_iterable(short_sig)
    naive_hello = convert_bytes_naive_iterable(hello_sig)

    print(f"Engine check : {engine_note}")
    print(f"Short input  : {short_sig!r}  ->  tuple(sig) == {tuple(short_sig)!r}")
    print(f"Baseline err : {baseline_err}\n")

    rows = [
        (
            "1. Baseline ff2abfa1: convert(sig, bytes)",
            base_short_cell,
            base_hello_cell,
            "Blocked before ABI encoding",
        ),
        (
            "2. Naive 1B-v + (v, r, s) iterable join",
            _fmt_hex(naive_short),
            _fmt_hex(naive_hello),
            check_rsv_layout(naive_hello),
        ),
        (
            "3. Explicit VRS: convert(sig.encode_vrs(), bytes)",
            _fmt_hex(short_sig.encode_vrs()),
            _fmt_hex(explicit_vrs),
            check_rsv_layout(explicit_vrs),
        ),
        (
            "4. PR #2905 fe13920d: convert(sig, bytes)",
            _fmt_hex(patched_short),
            _fmt_hex(patched_hello),
            check_rsv_layout(patched_hello),
        ),
    ]

    col_path = "Conversion path"
    col_short_hdr = "Short (v=27,r=1,s=2)"
    col_full_hdr = 'Full "Hello Apes!" sig'
    header = (
        f"{col_path:<49} | {col_short_hdr:<33} | "
        f"{col_full_hdr:<33} | 65B RSV layout check (full vector)"
    )
    print(header)
    print("-" * len(header))
    for label, col_short, col_full, col_reader in rows:
        print(f"{label:<49} | {col_short:<33} | {col_full:<33} | {col_reader}")

    print("\nCalldata & scope check:")
    print(
        f"  functionWithCalldata(sig) : 0x{calldata[:4].hex()} + 160B ABI payload = "
        f"{len(calldata)} bytes (decodes back to 65B RSV)"
    )
    print("  TransactionSignature      : still raises ConversionError (outside built-in converter)")


if __name__ == "__main__":
    main()
