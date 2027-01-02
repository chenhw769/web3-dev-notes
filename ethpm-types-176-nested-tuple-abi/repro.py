#!/usr/bin/env python3
"""Minimal zero-dependency reproduction for ApeWorX/ethpm-types PR #176.

Demonstrates why nested tuple ABI signatures such as:
  - Event : Settled(((address,uint256),uint256) indexed order, bytes32 salt)
  - Method: submit(((address,uint256),uint256)[] orders, bytes32 salt)

produce a deceptive "selector mirage" on base commit `5429f7a`:
  1. `_parse_signature_inputs` stops at the first inner `)`, splitting one nested
     tuple input into two malformed fragments (`'((address,uint256)'`, `'uint256)'`)
     followed by the valid `'bytes32'` input (3 inputs instead of 2).
  2. Joining the input types with `","` in `.selector` restores the canonical
     signature string; its Keccak-256 hash yields the expected event `topic[0]`
     (`0xb400bfa4…`) or 4-byte method selector (`0xa8a51b3a`), hiding the bug from
     selector-only unit tests.
  3. Filtering this event by `order` via `EventABI.encode_topics({"order": ...})`
     raises `eth_abi.exceptions.ParseError` on `'uint256)'`.

Runs with the Python 3.10+ standard library alone (including pure-Python Keccak-256
for exact selector and indexed-struct topic verification). If `eth-abi` is installed
in the active Python environment, it also cross-checks real `eth_abi.grammar.parse`
behavior.
"""

from __future__ import annotations

from dataclasses import dataclass

# --- Pure-Python Keccak-256 (Ethereum / original Keccak padding 0x01, not NIST SHA3 0x06) ---
_RC = (
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
    0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
    0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
    0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
    0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
)
_ROT = (
    (0, 36, 3, 41, 18),
    (1, 44, 10, 45, 2),
    (62, 6, 43, 15, 61),
    (28, 55, 25, 21, 56),
    (27, 20, 39, 8, 14),
)
_MASK64 = (1 << 64) - 1


def _rol64(val: int, shift: int) -> int:
    return ((val << shift) | (val >> (64 - shift))) & _MASK64 if shift else val


def keccak256(data: bytes) -> bytes:
    state = [[0] * 5 for _ in range(5)]
    rate = 136  # 1088 bits for Keccak-256
    padded = bytearray(data)
    padded.append(0x01)
    while len(padded) % rate != 0:
        padded.append(0x00)
    padded[-1] ^= 0x80

    for offset in range(0, len(padded), rate):
        block = padded[offset : offset + rate]
        for i in range(rate // 8):
            lane = int.from_bytes(block[i * 8 : (i + 1) * 8], "little")
            state[i % 5][i // 5] ^= lane
        for rc in _RC:
            c = [state[x][0] ^ state[x][1] ^ state[x][2] ^ state[x][3] ^ state[x][4] for x in range(5)]
            d = [c[(x - 1) % 5] ^ _rol64(c[(x + 1) % 5], 1) for x in range(5)]
            for x in range(5):
                for y in range(5):
                    state[x][y] ^= d[x]
            b = [[0] * 5 for _ in range(5)]
            for x in range(5):
                for y in range(5):
                    b[y][(2 * x + 3 * y) % 5] = _rol64(state[x][y], _ROT[x][y])
            for x in range(5):
                for y in range(5):
                    state[x][y] = b[x][y] ^ ((~b[(x + 1) % 5][y] & _MASK64) & b[(x + 2) % 5][y])
            state[0][0] ^= rc

    out = bytearray()
    for y in range(5):
        for x in range(5):
            out.extend(state[x][y].to_bytes(8, "little"))
            if len(out) >= 32:
                return bytes(out[:32])
    raise RuntimeError("Unreachable")


# --- Exact base (`5429f7a`) vs. patched (`0e51a6b`) `ethpm_types.utils` parsers ---


def split_signature_head(sig: str) -> tuple[str, str]:
    std_sig = sig.split(" -> ")[0]
    index = std_sig.find("(")
    name = std_sig[:index].strip()
    remainder = std_sig[index:].strip()[1:-1]
    return name, remainder


def parse_inputs_base_5429f7a(abi_str: str) -> list[tuple[str, str, str]]:
    """Verbatim logic from ethpm_types/utils.py L123-178 at base commit 5429f7a."""
    if not abi_str:
        return []

    result: list[tuple[str, str, str]] = []
    type_ = ""
    indexed = ""
    name = ""
    characters = [c for c in abi_str]
    working_on = "type"
    while characters:
        character = characters.pop(0)
        if character == ",":
            result.append((type_, indexed, name))
            type_ = indexed = name = ""
            working_on = "type"
            while characters and characters[0] == " ":
                characters.pop(0)
            continue

        if character == " ":
            if working_on == "type":
                working_on = "name"
            rest = "".join(characters)
            if rest == "indexed" or rest.startswith("indexed ") or rest.startswith("indexed,"):
                indexed = "indexed"
                characters = characters[len("indexed") :]
                if characters and characters[0] == " ":
                    characters.pop(0)
            continue

        elif character == "(":
            # BUG on 5429f7a: stops at the very first closing parenthesis `)`!
            type_ = "("
            end_tuple = None
            while end_tuple != ")":
                end_tuple = characters.pop(0)
                type_ = f"{type_}{end_tuple}"

        elif working_on == "type":
            type_ = f"{type_}{character}"

        elif working_on == "name":
            name = f"{name}{character}"

    if type_:
        result.append((type_, indexed, name))

    return result


def parse_inputs_patch_0e51a6b(abi_str: str) -> list[tuple[str, str, str]]:
    """Verbatim logic from ethpm_types/utils.py L123-182 at PR #176 commit 0e51a6b."""
    if not abi_str:
        return []

    result: list[tuple[str, str, str]] = []
    type_ = ""
    indexed = ""
    name = ""
    characters = [c for c in abi_str]
    working_on = "type"
    while characters:
        character = characters.pop(0)
        if character == ",":
            result.append((type_, indexed, name))
            type_ = indexed = name = ""
            working_on = "type"
            while characters and characters[0] == " ":
                characters.pop(0)
            continue

        if character == " ":
            if working_on == "type":
                working_on = "name"
            rest = "".join(characters)
            if rest == "indexed" or rest.startswith("indexed ") or rest.startswith("indexed,"):
                indexed = "indexed"
                characters = characters[len("indexed") :]
                if characters and characters[0] == " ":
                    characters.pop(0)
            continue

        elif character == "(":
            # FIX in PR #176: track parenthesis depth until the outer tuple closes.
            type_ = "("
            depth = 1
            while depth:
                character = characters.pop(0)
                type_ += character
                if character == "(":
                    depth += 1
                elif character == ")":
                    depth -= 1

        elif working_on == "type":
            type_ = f"{type_}{character}"

        elif working_on == "name":
            name = f"{name}{character}"

    if type_:
        result.append((type_, indexed, name))

    return result


def validate_canonical_abi_type_stdlib(type_str: str) -> None:
    """Minimal parenthesis-balance check for this example only."""
    depth = 0
    for idx, ch in enumerate(type_str, start=1):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                raise ValueError(f"Unexpected ')' at column {idx} in {type_str!r}")
    if depth != 0:
        raise ValueError(f"Unclosed '(' in {type_str!r}")


def encode_order_topic(parsed_inputs: list[tuple[str, str, str]], selector: str, order_val: tuple[tuple[str, int], int]) -> list[str]:
    """Models EventABI.encode_topics for `Settled(((address,uint256),uint256) indexed order, bytes32 salt)`."""
    topic0 = "0x" + keccak256(selector.encode("utf-8")).hex()
    topics = [topic0]
    for type_, indexed, name in parsed_inputs:
        if indexed != "indexed":
            continue
        if name == "order":
            validate_canonical_abi_type_stdlib(type_)
            (token_addr, amount), deadline = order_val
            addr_word = int(token_addr, 16).to_bytes(32, "big")
            amount_word = amount.to_bytes(32, "big")
            deadline_word = deadline.to_bytes(32, "big")
            # Solidity ABI spec: indexed static/dynamic struct topic is keccak256 of in-place member words
            topics.append("0x" + keccak256(addr_word + amount_word + deadline_word).hex())
    return topics


@dataclass(frozen=True)
class SignatureAudit:
    kind: str
    signature: str


CASES = (
    SignatureAudit(
        "EventABI.from_signature",
        "Settled(((address,uint256),uint256) indexed order, bytes32 salt)",
    ),
    SignatureAudit(
        "MethodABI.from_signature",
        "submit(((address,uint256),uint256)[] orders, bytes32 salt)",
    ),
)

EXPECTED_EVENT_TOPIC0 = "0xb400bfa4ed13f7eae11b70657eb89274ec184b1f0d36ebd4a53d7f22e1429b2f"
EXPECTED_ORDER_TOPIC1 = "0x6e0c627900b24bd432fe7b1f713f1b0744091a646a9fe4a65a18dfed21f2949c"
EXPECTED_METHOD_ID = "0xa8a51b3a"
SAMPLE_ORDER = (("0x0000000000000000000000000000000000000001", 2), 3)


def try_eth_abi_crosscheck() -> str:
    try:
        from eth_abi import grammar  # type: ignore[import-not-found]
        from eth_abi.exceptions import ParseError  # type: ignore[import-not-found]
    except ImportError:
        return "stdlib-only (install `eth-abi` to also cross-check `eth_abi.grammar.parse`)"

    for bad_type in ("((address,uint256)", "uint256)", "uint256)[]"):
        try:
            grammar.parse(bad_type)
        except ParseError:
            pass
        else:
            raise RuntimeError(f"Expected eth_abi ParseError for {bad_type!r}")

    for good_type in ("((address,uint256),uint256)", "((address,uint256),uint256)[]", "bytes32"):
        grammar.parse(good_type)

    return "verified against live `eth_abi.grammar.parse`"


def main() -> None:
    grammar_note = try_eth_abi_crosscheck()
    print(f"Grammar check : {grammar_note}\n")

    for case in CASES:
        name, inner = split_signature_head(case.signature)
        base_inputs = parse_inputs_base_5429f7a(inner)
        patch_inputs = parse_inputs_patch_0e51a6b(inner)

        base_selector = f"{name}({','.join(t for t, _, _ in base_inputs)})"
        patch_selector = f"{name}({','.join(t for t, _, _ in patch_inputs)})"

        if base_selector != patch_selector:
            raise RuntimeError(f"Unexpected selector difference: {base_selector} != {patch_selector}")

        digest_hex = keccak256(patch_selector.encode("utf-8")).hex()
        is_event = case.kind.startswith("Event")
        hash_disp = f"0x{digest_hex}" if is_event else f"0x{digest_hex[:8]}"

        if is_event and hash_disp != EXPECTED_EVENT_TOPIC0:
            raise RuntimeError(f"Event topic[0] mismatch: {hash_disp}")
        if not is_event and hash_disp != EXPECTED_METHOD_ID:
            raise RuntimeError(f"Method selector mismatch: {hash_disp}")

        print(f"=== {case.kind} ===")
        print(f"Input signature : {case.signature}")
        print(f".selector (BOTH): {patch_selector}")
        print(f"Selector hash   : {hash_disp}  <-- identical on base 5429f7a and patch 0e51a6b!")
        print(f"Base 5429f7a    : {len(base_inputs)} inputs -> {base_inputs}")
        print(f"Patch 0e51a6b   : {len(patch_inputs)} inputs -> {patch_inputs}")

        if is_event:
            expected_base_event = [
                ("((address,uint256)", "", ""),
                ("uint256)", "indexed", "order"),
                ("bytes32", "", "salt"),
            ]
            expected_patch_event = [
                ("((address,uint256),uint256)", "indexed", "order"),
                ("bytes32", "", "salt"),
            ]
            if base_inputs != expected_base_event or patch_inputs != expected_patch_event:
                raise RuntimeError("Unexpected parsed event inputs")
            try:
                encode_order_topic(base_inputs, base_selector, SAMPLE_ORDER)
            except ValueError as exc:
                print(f'Base topic model ({{"order": ...}}): simulated failure -> {exc}')
            else:
                raise RuntimeError("Expected base topic model to fail on malformed 'uint256)'")

            topics = encode_order_topic(patch_inputs, patch_selector, SAMPLE_ORDER)
            if topics != [EXPECTED_EVENT_TOPIC0, EXPECTED_ORDER_TOPIC1]:
                raise RuntimeError(f"Unexpected encoded topics: {topics}")
            print(f'Patch topic model ({{"order": ...}}): OK -> [{topics[0][:14]}…, {topics[1][:14]}…]')
            print(f"  topics[0] = {topics[0]}")
            print(f"  topics[1] = {topics[1]}")
        else:
            expected_base_method = [
                ("((address,uint256)", "", ""),
                ("uint256)[]", "", "orders"),
                ("bytes32", "", "salt"),
            ]
            expected_patch_method = [
                ("((address,uint256),uint256)[]", "", "orders"),
                ("bytes32", "", "salt"),
            ]
            if base_inputs != expected_base_method or patch_inputs != expected_patch_method:
                raise RuntimeError("Unexpected parsed method inputs")
            base_is_array = [t.endswith("]") for t, _, _ in base_inputs]
            patch_is_array = [t.endswith("]") for t, _, _ in patch_inputs]
            print(f"Base is_array per input       : {base_is_array} (broken fragment 'uint256)[]' flagged as array)")
            print(f"Patch is_array per input      : {patch_is_array} ('((address,uint256),uint256)[]' intact)")
        print()


if __name__ == "__main__":
    main()
