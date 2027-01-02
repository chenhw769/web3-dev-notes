#!/usr/bin/env python3
"""Zero-dependency offline reproduction for ApeWorX/ape PR #2894 (Refs #2573).

Demonstrates the EIP-191 (version 0x45, `personal_sign`) UTF-8 byte framing and
65-byte RSV serialization behind `ape accounts sign <MESSAGE>`:

  1. `"0x1234"` signed as 6 ASCII bytes (`encode_defunct(text="0x1234")`, tested in
     PR #2894) vs. verified as 2 raw hex bytes (`hexstr="0x1234"`) -> recovery
     succeeds and returns unrelated address `0x6D11...FEBF`.
  2. `"你好🐒"` signed with UTF-8 byte length `10` (`\\n10`) vs. verified with
     character count `3` (`\\n3`) -> recovery returns `0x247D...33Fa`.
  3. `"hello ape"` signed as 9 ASCII bytes (tested in PR #2894) vs. verified
     against piped `"hello ape\\n"` (10 bytes) -> recovery returns `0xC994...341d`.
  4. Ape `MessageSignature` internal `(v, r, s)` iteration order vs. `bytes(sig)`
     canonical 65-byte `r || s || v` serialization, plus simulated `signature is None`
     abort exit status `1` without emitting a signature string.

Runs with the Python 3.10+ standard library alone (and under `python3 -O`),
using a minimal self-contained educational Keccak-256 + RFC-6979 secp256k1
implementation on a public test vector (NOT constant-time; never use for real
keys or real funds). If `eth_account` and `eth_utils` are installed, it also
cross-checks all six digests, all three signatures, and all six recovery results.
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass

# Public deterministic test key (private key = 1); never use for real funds.
TEST_PRIVKEY_INT = 1
EXPECTED_SIGNER = "0x7E5F4552091A69125d5DfCb7b8C2659029395Bdf"

# --- Minimal educational Keccak-256 (0x01 padding, distinct from NIST SHA3-256) ---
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
    return ((val << shift) | (val >> (64 - shift))) & _MASK64


def keccak256(data: bytes) -> bytes:
    rate = 136
    buf = bytearray(data)
    buf.append(0x01)
    while len(buf) % rate != 0:
        buf.append(0x00)
    buf[-1] ^= 0x80

    st = [[0] * 5 for _ in range(5)]
    for off in range(0, len(buf), rate):
        for i in range(rate // 8):
            st[i % 5][i // 5] ^= int.from_bytes(buf[off + 8 * i : off + 8 * i + 8], "little")
        for rc in _RC:
            c = [st[x][0] ^ st[x][1] ^ st[x][2] ^ st[x][3] ^ st[x][4] for x in range(5)]
            d = [c[(x - 1) % 5] ^ _rol64(c[(x + 1) % 5], 1) for x in range(5)]
            for x in range(5):
                for y in range(5):
                    st[x][y] ^= d[x]
            b = [[0] * 5 for _ in range(5)]
            for x in range(5):
                for y in range(5):
                    b[y][(2 * x + 3 * y) % 5] = _rol64(st[x][y], _ROT[x][y])
            for x in range(5):
                for y in range(5):
                    st[x][y] = b[x][y] ^ ((~b[(x + 1) % 5][y]) & b[(x + 2) % 5][y])
            st[0][0] ^= rc
    return b"".join(st[i % 5][i // 5].to_bytes(8, "little") for i in range(4))


# --- Minimal educational secp256k1 + RFC 6979 + Ethereum ecrecover ---
_P = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F
_N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
_G = (
    0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798,
    0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8,
)
Point = tuple[int, int] | None


def _pt_add(p1: Point, p2: Point) -> Point:
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2 and (y1 + y2) % _P == 0:
        return None
    if p1 == p2:
        lam = (3 * x1 * x1) * pow(2 * y1, _P - 2, _P) % _P
    else:
        lam = (y2 - y1) * pow(x2 - x1, _P - 2, _P) % _P
    x3 = (lam * lam - x1 - x2) % _P
    return (x3, (lam * (x1 - x3) - y1) % _P)


def _pt_mul(scalar: int, pt: Point = _G) -> Point:
    res: Point = None
    cur = pt
    k = scalar
    while k:
        if k & 1:
            res = _pt_add(res, cur)
        cur = _pt_add(cur, cur)
        k >>= 1
    return res


def _rfc6979_k(priv_int: int, msg_hash: bytes) -> int:
    x = priv_int.to_bytes(32, "big")
    h1 = (int.from_bytes(msg_hash, "big") % _N).to_bytes(32, "big")
    v = b"\x01" * 32
    k = b"\x00" * 32
    k = hmac.new(k, v + b"\x00" + x + h1, hashlib.sha256).digest()
    v = hmac.new(k, v, hashlib.sha256).digest()
    k = hmac.new(k, v + b"\x01" + x + h1, hashlib.sha256).digest()
    v = hmac.new(k, v, hashlib.sha256).digest()
    while True:
        v = hmac.new(k, v, hashlib.sha256).digest()
        cand = int.from_bytes(v, "big")
        if 1 <= cand < _N:
            return cand
        k = hmac.new(k, v + b"\x00", hashlib.sha256).digest()
        v = hmac.new(k, v, hashlib.sha256).digest()


def to_checksum_address(raw20: bytes) -> str:
    hex_addr = raw20.hex()
    digest_hex = keccak256(hex_addr.encode("ascii")).hex()
    return "0x" + "".join(
        ch.upper() if int(digest_hex[idx], 16) >= 8 else ch for idx, ch in enumerate(hex_addr)
    )


@dataclass(frozen=True)
class SimMessageSignature:
    """Mirrors `ape.types.signatures.MessageSignature`: VRS fields/iter, RSV `__bytes__`."""

    v: int
    r: bytes
    s: bytes

    def __iter__(self):
        yield self.v
        yield self.r
        yield self.s

    def encode_vrs(self) -> bytes:
        return bytes([self.v]) + self.r.rjust(32, b"\x00") + self.s.rjust(32, b"\x00")

    def encode_rsv(self) -> bytes:
        return self.r.rjust(32, b"\x00") + self.s.rjust(32, b"\x00") + bytes([self.v])

    def __bytes__(self) -> bytes:
        return self.encode_rsv()


def sign_digest(priv_int: int, digest32: bytes) -> SimMessageSignature:
    z = int.from_bytes(digest32, "big") % _N
    k = _rfc6979_k(priv_int, digest32)
    pt = _pt_mul(k)
    if pt is None:
        raise RuntimeError("Unexpected point at infinity")
    rx, ry = pt
    if rx >= _N:
        raise RuntimeError("Unexpected rx >= N edge case on test vector")
    r = rx
    v_parity = ry & 1
    s = (pow(k, _N - 2, _N) * (z + r * priv_int)) % _N
    if s > _N // 2:
        s = _N - s
        v_parity ^= 1
    return SimMessageSignature(v=27 + v_parity, r=r.to_bytes(32, "big"), s=s.to_bytes(32, "big"))


def recover_from_rsv(digest32: bytes, sig65_rsv: bytes) -> str:
    if len(sig65_rsv) != 65:
        raise ValueError(f"Expected 65-byte signature, got {len(sig65_rsv)}")
    r = int.from_bytes(sig65_rsv[:32], "big")
    s = int.from_bytes(sig65_rsv[32:64], "big")
    v = sig65_rsv[64]
    if v in (0, 1):
        v += 27
    if v not in (27, 28) or not (1 <= r < _N and 1 <= s < _N):
        raise ValueError(f"Invalid RSV signature byte v=0x{sig65_rsv[64]:02x} ({sig65_rsv[64]})")
    y_sq = (pow(r, 3, _P) + 7) % _P
    y = pow(y_sq, (_P + 1) // 4, _P)
    if (y * y) % _P != y_sq:
        raise ValueError("r does not correspond to a curve point")
    if (y & 1) != (v - 27):
        y = _P - y
    r_pt = (r, y)
    z = int.from_bytes(digest32, "big") % _N
    r_inv = pow(r, _N - 2, _N)
    q_pt = _pt_add(_pt_mul((s * r_inv) % _N, r_pt), _pt_mul((-z * r_inv) % _N, _G))
    if q_pt is None:
        raise ValueError("Recovered point at infinity")
    pub64 = q_pt[0].to_bytes(32, "big") + q_pt[1].to_bytes(32, "big")
    return to_checksum_address(keccak256(pub64)[-20:])


def eip191_frame_utf8_text(message: str) -> bytes:
    body = message.encode("utf-8")
    return b"\x19Ethereum Signed Message:\n" + str(len(body)).encode("ascii") + body


def sim_ape_accounts_sign(message: str, *, confirmed: bool = True) -> tuple[int, str, str]:
    """Model the signature output string and exit status of `ape accounts sign`.

    Interactive prompt text, logging, and terminal stream routing are not simulated.
    Returns `(exit_code, signature_output, error_message)`.
    """
    if not confirmed:
        # `account.sign_message(message)` returns `None` -> `cli_ctx.abort(...)`
        return (1, "", "The message was not signed.")
    digest = keccak256(eip191_frame_utf8_text(message))
    signature = sign_digest(TEST_PRIVKEY_INT, digest)
    return (0, "0x" + bytes(signature).hex(), "")


@dataclass(frozen=True)
class ContrastCase:
    label: str
    cli_text: str
    mismatched_label: str
    mismatched_preimage: bytes
    expected_exact_digest_hex: str
    expected_mismatched_digest_hex: str
    expected_sig_hex: str
    expected_wrong_recover: str


CASES = (
    ContrastCase(
        label='"0x1234" (PR #2894 test)',
        cli_text="0x1234",
        mismatched_label='hexstr="0x1234" (\\n2 + 2 raw bytes)',
        mismatched_preimage=b"\x19Ethereum Signed Message:\n2\x12\x34",
        expected_exact_digest_hex="0x088c70f4a0e94d341cd3100ca998ff87d69afc9d638ca43483f3cccafec99e93",
        expected_mismatched_digest_hex="0x456d81ecedeaa272a18e100870c4def2ef78a70e3e077ba40e0a92114b5865c5",
        expected_sig_hex="0xef1d1eed8e2653c98df039e66429282b7713db37744595cf64da24734ed8706f37ffccd21dece430c5aa20d08610919bf4938837b71e7e98adfee028a5e51d971c",
        expected_wrong_recover="0x6D1139f329333a3b428270d1FF955C51F08dFEBF",
    ),
    ContrastCase(
        label='"你好🐒" (UTF-8 extra check)',
        cli_text="你好🐒",
        mismatched_label="char count \\n3 instead of \\n10 UTF-8 B",
        mismatched_preimage=b"\x19Ethereum Signed Message:\n3" + "你好🐒".encode("utf-8"),
        expected_exact_digest_hex="0x1eb5f958be2070bbcbe812a1b9a7d841e4fc58b0a85ac5e395cb57a0581f3f27",
        expected_mismatched_digest_hex="0xa9350cfdd94238e0890095dfd9aad0eb7eb9cb16c13b51466ee528bb40892549",
        expected_sig_hex="0x5f3188a5872f4104f37ee34dea3472b5dad42ad09372d3dd155e26ea7d618f9512b19b9effe51bf993dfcd9978192b2619159a6b7dac970cdb5a7eb2112d8cc71b",
        expected_wrong_recover="0x247DcAAeC9Bec9dCD08eB75a126Bb560060033Fa",
    ),
    ContrastCase(
        label='"hello ape" (PR #2894 test)',
        cli_text="hello ape",
        mismatched_label='piped trailing newline "hello ape\\n" (10B)',
        mismatched_preimage=eip191_frame_utf8_text("hello ape\n"),
        expected_exact_digest_hex="0xbf67c5f5776d366ac2889d02f52a4b263647197b1ad0dd22edf1dba2d341ce4b",
        expected_mismatched_digest_hex="0xf1aa8a088f95aa2f2e8c8c1f07ee7c49a50a1adae816a69a44d08837c335b33c",
        expected_sig_hex="0x2995a53e704ee74f84dd34ffb66e80f5277f8dd49b6e8fe2d52900d8cea6806164dc1e70f8c547a58ab9a1d4c1070e36769186988df8a2fb47252f23dac697771b",
        expected_wrong_recover="0xC99474Dc05a2F15e123c77d5503BEcc31A62341d",
    ),
)


def try_eth_account_crosscheck() -> str:
    try:
        from eth_account import Account  # type: ignore[import-not-found]
        from eth_account.messages import _hash_eip191_message, encode_defunct  # type: ignore[import-not-found]
        from eth_utils import keccak as sdk_keccak  # type: ignore[import-not-found]
    except ModuleNotFoundError:
        return "stdlib-only Keccak-256 + secp256k1 (install `eth-account` for live SDK cross-check)"

    acct = Account.from_key(TEST_PRIVKEY_INT.to_bytes(32, "big"))
    if acct.address != EXPECTED_SIGNER:
        raise RuntimeError(f"Signer mismatch: {acct.address} != {EXPECTED_SIGNER}")

    for case in CASES:
        msg = encode_defunct(text=case.cli_text)
        signed = acct.sign_message(msg)
        sdk_digest_hex = "0x" + bytes(signed.message_hash).hex()
        if sdk_digest_hex != case.expected_exact_digest_hex:
            raise RuntimeError(f"Exact digest mismatch on {case.cli_text!r}: {sdk_digest_hex}")
        sdk_hex = "0x" + bytes(signed.signature).hex()
        if sdk_hex != case.expected_sig_hex:
            raise RuntimeError(f"Signature mismatch on {case.cli_text!r}: {sdk_hex}")
        rec = Account.recover_message(msg, signature=sdk_hex)
        if rec != EXPECTED_SIGNER:
            raise RuntimeError(f"Recovery mismatch on {case.cli_text!r}: {rec}")

    wrong_hex_msg = encode_defunct(hexstr="0x1234")
    if "0x" + _hash_eip191_message(wrong_hex_msg).hex() != CASES[0].expected_mismatched_digest_hex:
        raise RuntimeError("Mismatched hexstr digest check failed")
    wrong_hex_rec = Account.recover_message(wrong_hex_msg, signature=CASES[0].expected_sig_hex)
    if wrong_hex_rec != CASES[0].expected_wrong_recover:
        raise RuntimeError(f"Unexpected hexstr recovery: {wrong_hex_rec}")

    sdk_bad_len_digest = sdk_keccak(CASES[1].mismatched_preimage)
    if "0x" + sdk_bad_len_digest.hex() != CASES[1].expected_mismatched_digest_hex:
        raise RuntimeError("Mismatched char-length digest check failed")
    wrong_len_rec = Account._recover_hash(
        sdk_bad_len_digest, signature=CASES[1].expected_sig_hex
    )
    if wrong_len_rec != CASES[1].expected_wrong_recover:
        raise RuntimeError(f"Unexpected char-len recovery: {wrong_len_rec}")

    wrong_nl_msg = encode_defunct(text="hello ape\n")
    if "0x" + _hash_eip191_message(wrong_nl_msg).hex() != CASES[2].expected_mismatched_digest_hex:
        raise RuntimeError("Mismatched newline digest check failed")
    wrong_nl_rec = Account.recover_message(wrong_nl_msg, signature=CASES[2].expected_sig_hex)
    if wrong_nl_rec != CASES[2].expected_wrong_recover:
        raise RuntimeError(f"Unexpected newline recovery: {wrong_nl_rec}")

    return "verified all 6 digests, 3 signatures, and 6 recoveries against installed `eth_account`"


def main() -> None:
    pub_pt = _pt_mul(TEST_PRIVKEY_INT)
    if pub_pt is None:
        raise RuntimeError("Failed to derive test public key")
    derived_signer = to_checksum_address(
        keccak256(pub_pt[0].to_bytes(32, "big") + pub_pt[1].to_bytes(32, "big"))[-20:]
    )
    if derived_signer != EXPECTED_SIGNER:
        raise RuntimeError(f"Derived signer {derived_signer} != {EXPECTED_SIGNER}")

    engine_note = try_eth_account_crosscheck()
    print(f"Engine check  : {engine_note}")
    print(f"Test signer   : {derived_signer} (public test key 0x00..01)\n")

    hdr = (
        f"{'CLI MESSAGE':<27} | {'chars/UTF-8':<11} | {'Exact text recover':<15} | "
        f"{'Mismatched verifier assumption':<39} | {'Silent wrong recover'}"
    )
    print(hdr)
    print("-" * len(hdr))

    for case in CASES:
        exact_digest = keccak256(eip191_frame_utf8_text(case.cli_text))
        mismatch_digest = keccak256(case.mismatched_preimage)
        if "0x" + exact_digest.hex() != case.expected_exact_digest_hex:
            raise RuntimeError(f"Stdlib exact digest mismatch on {case.cli_text!r}")
        if "0x" + mismatch_digest.hex() != case.expected_mismatched_digest_hex:
            raise RuntimeError(f"Stdlib mismatched digest mismatch on {case.cli_text!r}")

        code, sig_out, _ = sim_ape_accounts_sign(case.cli_text, confirmed=True)
        if code != 0 or sig_out != case.expected_sig_hex:
            raise RuntimeError(f"Unexpected CLI output on {case.cli_text!r}: {code}, {sig_out}")

        sig_bytes = bytes.fromhex(sig_out.removeprefix("0x"))
        exact_rec = recover_from_rsv(exact_digest, sig_bytes)
        wrong_rec = recover_from_rsv(mismatch_digest, sig_bytes)
        if exact_rec != EXPECTED_SIGNER:
            raise RuntimeError(f"Exact recovery failed on {case.cli_text!r}: {exact_rec}")
        if wrong_rec != case.expected_wrong_recover:
            raise RuntimeError(f"Wrong-recovery mismatch on {case.cli_text!r}: {wrong_rec}")

        body_len = len(case.cli_text.encode("utf-8"))
        counts = f"{len(case.cli_text)}c / {body_len}B"
        short_ok = f"{exact_rec[:6]}…{exact_rec[-4:]}"
        print(
            f"{case.label:<27} | {counts:<11} | {short_ok:<15} | "
            f"{case.mismatched_label:<39} | {wrong_rec}"
        )

    # Check VRS vs RSV serialization contrast on "hello ape"
    hello_digest = keccak256(eip191_frame_utf8_text("hello ape"))
    hello_sig = sign_digest(TEST_PRIVKEY_INT, hello_digest)
    v, r, s = hello_sig  # Python iteration yields (v, r, s)
    rsv_hex = "0x" + bytes(hello_sig).hex()
    vrs_bytes = hello_sig.encode_vrs()
    vrs_error = ""
    try:
        recover_from_rsv(hello_digest, vrs_bytes)
    except ValueError as exc:
        vrs_error = str(exc)
    if vrs_error != "Invalid RSV signature byte v=0x77 (119)":
        raise RuntimeError(f"Unexpected VRS result: {vrs_error!r}")

    # Check simulated declined / unsigned exit behavior (`signature is None`)
    dec_code, dec_sig_out, dec_err = sim_ape_accounts_sign("hello ape", confirmed=False)
    if dec_code != 1 or dec_sig_out != "":
        raise RuntimeError(f"Unexpected declined result: {(dec_code, dec_sig_out, dec_err)}")

    print("\nSignature serialization and simulated failure behavior (`src/ape_accounts/_cli.py#L194-L204`):")
    print(f"  tuple(sig) unpack order : (v={v}, r=0x{r.hex()[:8]}…, s=0x{s.hex()[:8]}…)  [VRS]")
    print(f"  bytes(sig) hex (RSV)    : {rsv_hex[:18]}…{rsv_hex[-10:]} ({len(rsv_hex)} chars)")
    print(f"  Demo RSV check on VRS   : ValueError -> {vrs_error} (`eth_account` raises BadSignature)")
    print(f"  Unsigned (`sig is None`): exit={dec_code}, signature_output={dec_sig_out!r}, abort_msg={dec_err!r}")


if __name__ == "__main__":
    main()
