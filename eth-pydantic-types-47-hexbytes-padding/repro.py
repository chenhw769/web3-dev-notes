#!/usr/bin/env python3
"""Minimal offline reproduction for ApeWorX/eth-pydantic-types PR #47.

Demonstrates why `0x1234` (int) and `"0x1234"` (str) pad on opposite sides in
fixed-size Pydantic EVM hex fields (`HexStr20`, `HexBytes20`, `HexStr32`,
`HexBytes32`) vs. `Address` and `HexInt`, plus nibble/byte coercion rules and
the oversized 32-byte ABI indexed-address topic boundary.

Runs with zero third-party packages using Python 3.10+ standard library only
(including under `python3 -O repro.py`). When `eth_pydantic_types` and
`pydantic` are installed in the active environment, it also cross-checks
representative cases against live Pydantic `BaseModel` validation.
"""

from __future__ import annotations

from enum import Enum
from importlib.util import find_spec


def check(condition: bool, message: str) -> None:
    """Explicit verification helper that remains active under `python3 -O`."""
    if not condition:
        raise AssertionError(message)


class RefPadDirection(str, Enum):
    LEFT = "left"
    RIGHT = "right"


def ref_validate_hex_str(value: str) -> str:
    """Reference mirror of `eth_pydantic_types.utils.validate_hex_str` (`8d6cd37`)."""
    hex_value = (value[2:] if value[:2] in ("0x", "0X") else value).lower()
    if set(hex_value) - set("1234567890abcdef"):
        raise ValueError(f"Invalid hex string: {value!r}")
    if len(hex_value) % 2 != 0:
        hex_value = f"0{hex_value}"
    return f"0x{hex_value}"


def ref_int_to_hex_bytes(value: int) -> bytes:
    """Reference mirror of `hexbytes.HexBytes(int)` for non-negative integers."""
    if value < 0:
        raise ValueError(f"Negative integers cannot convert to hex bytes: {value}")
    if value == 0:
        return b"\x00"
    byte_len = (value.bit_length() + 7) // 8
    return value.to_bytes(byte_len, byteorder="big")


def ref_coerce_hexstr_size(
    val: str,
    byte_size: int,
    pad: RefPadDirection,
) -> str:
    """Reference mirror of `eth_pydantic_types.utils._coerce_hexstr_size` (`8d6cd37`)."""
    target_chars = byte_size * 2
    raw = val[2:] if val.startswith("0x") else val
    if len(raw) == target_chars:
        return f"0x{raw}"

    # Only oversized values strip leading zeros; short values keep them (#43).
    stripped = raw.lstrip("0") if len(raw) > target_chars else raw
    if len(stripped) % 2 != 0:
        stripped = f"0{stripped}"
    if len(stripped) > target_chars:
        raise ValueError(f"Value exceeds {byte_size} bytes: 0x{raw}")

    zeroes = "0" * (target_chars - len(stripped))
    body = f"{zeroes}{stripped}" if pad is RefPadDirection.LEFT else f"{stripped}{zeroes}"
    return f"0x{body}"


def ref_bound_hex_str(
    value: int | str | bytes,
    byte_size: int,
    pad: RefPadDirection | None = None,
) -> str:
    """Reference mirror of `BoundHexStr.__eth_pydantic_validate__` (`8d6cd37`)."""
    chosen_pad = pad or (
        RefPadDirection.LEFT if isinstance(value, int) else RefPadDirection.RIGHT
    )
    if isinstance(value, bytes):
        norm = f"0x{value.hex()}"
    elif isinstance(value, str):
        norm = ref_validate_hex_str(value)
    elif isinstance(value, int):
        norm = f"0x{ref_int_to_hex_bytes(value).hex()}"
    else:
        raise TypeError(f"Unsupported type: {type(value)!r}")
    return ref_coerce_hexstr_size(norm, byte_size=byte_size, pad=chosen_pad)


def ref_bound_hex_bytes(
    value: int | str | bytes,
    byte_size: int,
    pad: RefPadDirection | None = None,
) -> bytes:
    """Reference mirror of `BoundHexBytes.__eth_pydantic_validate__` (`8d6cd37`)."""
    as_hex = ref_bound_hex_str(value, byte_size=byte_size, pad=pad)
    return bytes.fromhex(as_hex[2:])


def ref_address_hex(value: int | str | bytes) -> str:
    """Reference mirror of `Address.__eth_pydantic_validate__` (lowercase pre-checksum)."""
    return ref_bound_hex_str(value, byte_size=20, pad=RefPadDirection.LEFT)


def run_stdlib_verification() -> list[tuple[str, str, str, str]]:
    rows: list[tuple[str, str, str, str]] = []

    # 1. Core contrast: 0x1234 (int) vs "0x1234" (str) / b"\x12\x34" (bytes) on 20-byte fields
    s20_int = ref_bound_hex_str(0x1234, 20)
    b20_int = ref_bound_hex_bytes(0x1234, 20)
    check(s20_int == "0x" + "00" * 18 + "1234", f"Unexpected s20_int: {s20_int}")
    check(b20_int == bytes(18) + bytes.fromhex("1234"), "Unexpected b20_int")
    rows.append(("HexStr20 / HexBytes20", "0x1234 (int)", "LEFT", s20_int))

    s20_str = ref_bound_hex_str("0x1234", 20)
    b20_str = ref_bound_hex_bytes("0x1234", 20)
    b20_raw = ref_bound_hex_bytes(b"\x12\x34", 20)
    check(s20_str == "0x1234" + "00" * 18, f"Unexpected s20_str: {s20_str}")
    check(b20_str == bytes.fromhex("1234") + bytes(18), "Unexpected b20_str")
    check(b20_raw == b20_str, "Unexpected b20_raw bytes mismatch")
    rows.append(("HexStr20 / HexBytes20", '"0x1234" (str)', "RIGHT", s20_str))

    addr_str = ref_address_hex("0x1234")
    addr_int = ref_address_hex(0x1234)
    check(addr_str == "0x" + "00" * 18 + "1234", f"Unexpected addr_str: {addr_str}")
    check(addr_int == addr_str, f"Unexpected addr_int: {addr_int}")
    rows.append(("Address (HexStr20)", '"0x1234" (str)', "LEFT", addr_str))

    s20_override = ref_bound_hex_str(0x1234, 20, pad=RefPadDirection.RIGHT)
    check(s20_override == "0x1234" + "00" * 18, f"Unexpected override: {s20_override}")
    rows.append(("HexStr20 (PadDirection.RIGHT)", "0x1234 (int)", "RIGHT", s20_override))

    # 2. PR #47 README examples: odd nibble "0x123" vs leading-zero-byte "0x000123"
    any_hex = ref_validate_hex_str("0x123")
    s32_odd = ref_bound_hex_str("0x123", 32)
    s32_lead00 = ref_bound_hex_str("0x000123", 32)
    b32_lead00 = ref_bound_hex_bytes("0x000123", 32)
    check(any_hex == "0x0123", f"Unexpected odd-nibble normalization: {any_hex}")
    check(s32_odd == "0x0123" + "00" * 30, f"Unexpected s32_odd: {s32_odd}")
    check(s32_lead00 == "0x000123" + "00" * 29, f"Unexpected s32_lead00: {s32_lead00}")
    check(b32_lead00 == bytes.fromhex("000123") + bytes(29), "Unexpected b32_lead00")

    # 3. Oversized 32-byte ABI log topic boundary when 20-byte address starts with 0x00
    vanity_20b = "00ab5801a7d398351b8be11c439e05c5b3259aec"
    topic_32b = "0x" + "00" * 12 + vanity_20b
    topic_as_addr = ref_address_hex(topic_32b)
    topic_as_s20 = ref_bound_hex_str(topic_32b, 20)
    topic_as_b20 = ref_bound_hex_bytes(topic_32b, 20)
    check(topic_as_addr == f"0x{vanity_20b}", f"Unexpected topic_as_addr: {topic_as_addr}")
    check(
        topic_as_s20 == f"0x{vanity_20b[2:]}00",
        f"Unexpected topic_as_s20: {topic_as_s20}",
    )
    check(
        topic_as_b20 == bytes.fromhex(f"{vanity_20b[2:]}00"),
        "Unexpected topic_as_b20",
    )

    return rows


def try_live_pydantic_crosscheck() -> str:
    if find_spec("eth_pydantic_types") is None:
        return "SKIPPED (eth_pydantic_types not installed; stdlib reference passed)"

    import importlib.metadata
    import pydantic
    from pydantic import BaseModel, field_validator
    from eth_pydantic_types import (
        Address,
        HexBytes,
        HexBytes20,
        HexBytes32,
        HexStr,
        HexStr20,
        HexStr32,
    )
    from eth_pydantic_types.hex import HexInt
    from eth_pydantic_types.utils import PadDirection

    class Contrast20(BaseModel):
        s20: HexStr20
        b20: HexBytes20
        addr: Address

    from_int = Contrast20(s20=0x1234, b20=0x1234, addr=0x1234)
    from_str = Contrast20(s20="0x1234", b20="0x1234", addr="0x1234")
    from_bytes = Contrast20(s20=b"\x12\x34", b20=b"\x12\x34", addr=b"\x12\x34")
    check(from_int.s20 == "0x" + "00" * 18 + "1234", "Live int s20 mismatch")
    check(from_int.b20 == bytes(18) + bytes.fromhex("1234"), "Live int b20 mismatch")
    check(from_str.s20 == "0x1234" + "00" * 18, "Live str s20 mismatch")
    check(from_str.b20 == bytes.fromhex("1234") + bytes(18), "Live str b20 mismatch")
    check(from_bytes.s20 == from_str.s20 and from_bytes.b20 == from_str.b20, "Live bytes mismatch")
    check(from_str.addr == "0x" + "00" * 18 + "1234", "Live str addr mismatch")
    check(from_int.addr == from_str.addr and from_bytes.addr == from_str.addr, "Live addr mismatch")

    # Ordinary Python construction vs validator hook boundary:
    check(len(HexBytes20(0x1234)) == 2, "Direct HexBytes20(0x1234) bypasses validation")
    check(len(HexStr20("0x1234")) == 6, 'Direct HexStr20("0x1234") bypasses validation')

    # PR #47 README blocks 1, 2, 3, and 8:
    class TxStr(BaseModel):
        hash_any_size: HexStr
        sized_hash: HexStr32

    tx_s = TxStr(hash_any_size="0x123", sized_hash="0x000123")
    tx_s_odd = TxStr(hash_any_size="0x123", sized_hash="0x123")
    check(tx_s.hash_any_size == "0x0123", "Live HexStr odd-nibble mismatch")
    check(tx_s.sized_hash == "0x000123" + "00" * 29, "Live HexStr32 mismatch")
    check(tx_s_odd.sized_hash == "0x0123" + "00" * 30, "Live HexStr32 odd-nibble mismatch")

    class TxBytes(BaseModel):
        hash_any_size: HexBytes
        sized_hash: HexBytes32

    tx_b = TxBytes(hash_any_size="0x123", sized_hash="0x000123")
    check(tx_b.hash_any_size == bytes.fromhex("0123"), "Live HexBytes mismatch")
    check(
        tx_b.sized_hash == bytes.fromhex("000123") + bytes(29),
        "Live HexBytes32 mismatch",
    )

    class TxInt(BaseModel):
        nonce: HexInt
        gas: HexInt

    tx_i = TxInt(nonce="0x123", gas="0x000123")
    check(tx_i.nonce == 291 and isinstance(tx_i.nonce, int), "Live HexInt nonce mismatch")
    check(tx_i.gas == 291 and isinstance(tx_i.gas, int), "Live HexInt gas mismatch")
    check(
        tx_i.model_dump() == {"nonce": "0x123", "gas": "0x123"},
        "Live HexInt dump mismatch",
    )

    class RightPadOverride(BaseModel):
        my_str: HexStr20
        my_bytes: HexBytes20

        @field_validator("my_str", "my_bytes", mode="before")
        @classmethod
        def validate_value(cls, value, info):
            field_type = cls.model_fields[info.field_name].annotation
            return field_type.__eth_pydantic_validate__(value, pad=PadDirection.RIGHT)

    over = RightPadOverride(my_str=0x1234, my_bytes=0x1234)
    check(over.my_str == "0x1234" + "00" * 18, "Live override str mismatch")
    check(over.my_bytes == bytes.fromhex("1234") + bytes(18), "Live override bytes mismatch")

    # 32-byte ABI topic with leading 0x00 byte in 20-byte address (including EIP-55 casing):
    vanity = "00ab5801a7d398351b8be11c439e05c5b3259aec"
    topic = "0x" + "00" * 12 + vanity
    from_topic = Contrast20(s20=topic, b20=topic, addr=topic)
    check(
        from_topic.addr == "0x00ab5801A7d398351B8Be11c439e05c5B3259Aec",
        "Live topic Address EIP-55 mismatch",
    )
    check(from_topic.s20 == f"0x{vanity[2:]}00", "Live topic HexStr20 shift mismatch")
    check(
        from_topic.b20 == bytes.fromhex(f"{vanity[2:]}00"),
        "Live topic HexBytes20 shift mismatch",
    )

    ept_ver = importlib.metadata.version("eth-pydantic-types")
    return f"PASSED (eth-pydantic-types {ept_ver}, pydantic {pydantic.__version__})"


def main() -> None:
    rows = run_stdlib_verification()
    live_status = try_live_pydantic_crosscheck()

    print("eth-pydantic-types fixed-size padding & coercion check (PR #47)")
    print("-" * 78)
    print(f"{'Pydantic Field':<28} {'Input':<16} {'Pad':<6} {'Validated 20-Byte Hex'}")
    print("-" * 78)
    for field_name, raw_in, direction, out_hex in rows:
        short = f"{out_hex[:10]}...{out_hex[-8:]}"
        print(f"{field_name:<28} {raw_in:<16} {direction:<6} {short} ({len(out_hex) - 2} hex)")
    print("-" * 78)
    print('HexStr   <- "0x123"    -> "0x0123" (odd nibble left-padded to whole bytes)')
    print('HexStr32 <- "0x000123" -> "0x000123" + "00"*29 (keeps leading 0x00, pads RIGHT)')
    print(f"Live eth_pydantic_types cross-check: {live_status}")


if __name__ == "__main__":
    main()
