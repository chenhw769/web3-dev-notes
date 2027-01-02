#!/usr/bin/env python3
"""Minimal offline reproduction for ApeWorX/ape PR #2908 (Refs #2705).

Demonstrates why three EVM addresses that all return `eth_getCode == 0x`
behave differently under:
  1. Upfront `codesize > 0` gating (baseline `ff2abfa1`)
  2. Static `PRECOMPILE_ADDRESSES` allowlisting (silent `0` trap on inactive forks)
  3. Read-only `eth_call` probe + non-empty `returndata` guard (patch `528c1886`)

Runs with the Python 3.10+ standard library alone (no RPC, wallet, or third-party
packages required). If both `eth-tester` and a compatible `py-evm` backend
(`eth-tester[py-evm]`) are installed, it also cross-checks the raw `eth_getCode`
and `eth_call` responses against a local `PyEVMBackend`.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256

# 1. Exact 100-byte ABI calldata sent by `sha_instance.hashPayload(b"ape-precompile")`:
#    selector = keccak256("hashPayload(bytes)")[:4] = 0xc58b0a4d
#    offset   = 32 (0x20)
#    length   = 14 (0x0e)
#    payload  = b"ape-precompile" right-padded to 32 bytes
SELECTOR_HASH_PAYLOAD = bytes.fromhex("c58b0a4d")  # hashPayload(bytes)
SELECTOR_VERIFY_P256 = bytes.fromhex("75e36616")  # synthetic test ABI verify(bytes32); native EIP-7951 uses 160 raw bytes
SELECTOR_ORACLE_PX = bytes.fromhex("c0f0f5ef")  # oraclePx(uint32)

PAYLOAD = b"ape-precompile"
HASH_PAYLOAD_CALLDATA = (
    SELECTOR_HASH_PAYLOAD
    + (32).to_bytes(32, "big")
    + len(PAYLOAD).to_bytes(32, "big")
    + PAYLOAD.ljust(32, b"\x00")
)
VERIFY_CALLDATA = SELECTOR_VERIFY_P256 + (b"\x01" * 32)
ORACLE_CALLDATA = SELECTOR_ORACLE_PX + (3).to_bytes(32, "big")

# Static precompile table from `ape.utils.misc.PRECOMPILE_ADDRESSES` (includes 0x01..0x11 and 0x100)
STATIC_PRECOMPILE_ADDRESSES = frozenset({*range(0x01, 0x12), 0x100})

ADDR_SHA256 = "0x0000000000000000000000000000000000000002"
ADDR_P256_INACTIVE = "0x0000000000000000000000000000000000000100"
ADDR_UNDEPLOYED = "0x1E010D9BAEf8D1405EdcE7B9E95cc4CbeCe29fdC"


@dataclass(frozen=True)
class ProbeCase:
    label: str
    address: str
    calldata: bytes
    output_kind: str  # "bytes32" or "uint"


CASES = (
    ProbeCase("Active SHA-256 (0x02)", ADDR_SHA256, HASH_PAYLOAD_CALLDATA, "bytes32"),
    ProbeCase("Inactive P256VERIFY (0x100)", ADDR_P256_INACTIVE, VERIFY_CALLDATA, "uint"),
    ProbeCase("Undeployed contract (0x1E01…)", ADDR_UNDEPLOYED, ORACLE_CALLDATA, "uint"),
)


def is_static_evm_precompile(address: str) -> bool:
    return address.lower().startswith("0x") and 0 < int(address, 16) in STATIC_PRECOMPILE_ADDRESSES


def prague_vm_get_code(_address: str) -> bytes:
    """All three target addresses store zero bytes of account bytecode."""
    return b""


def prague_vm_eth_call(address: str, data: bytes) -> bytes:
    """Models PragueVM results for these three cases."""
    if int(address, 16) == 0x02:
        return sha256(data).digest()
    # Neither inactive 0x100 (on PragueVM) nor an undeployed contract has code or an active handler.
    # In the EVM, a message call to a codeless non-precompile address returns empty returndata.
    return b""


def ape_decode_single_word(returndata: bytes, output_kind: str) -> str:
    """Models Ape's empty-output zero fallback for these single-word examples."""
    if not returndata:
        return "0x" + ("00" * 8) + "…" if output_kind == "bytes32" else "0"
    padded = returndata.rjust(32, b"\x00") if len(returndata) < 32 else returndata[:32]
    if output_kind == "bytes32":
        return "0x" + padded[:8].hex() + "…"
    return str(int.from_bytes(padded, "big"))


def eval_baseline_ff2abfa1(case: ProbeCase) -> str:
    if len(prague_vm_get_code(case.address)) == 0:
        return "ContractNotDeployedError"
    return ape_decode_single_word(prague_vm_eth_call(case.address, case.calldata), case.output_kind)


def eval_static_allowlist(case: ProbeCase) -> str:
    has_code = len(prague_vm_get_code(case.address)) > 0
    if not has_code and not is_static_evm_precompile(case.address):
        return "ContractNotDeployedError"
    raw = prague_vm_eth_call(case.address, case.calldata)
    return ape_decode_single_word(raw, case.output_kind)


def eval_patch_528c1886(case: ProbeCase) -> str:
    has_code = len(prague_vm_get_code(case.address)) > 0
    if not has_code and int(case.address, 16) == 0:
        return "ContractNotDeployedError"
    raw = prague_vm_eth_call(case.address, case.calldata)
    if not has_code and len(raw) == 0:
        return "ContractNotDeployedError"
    return ape_decode_single_word(raw, case.output_kind)


def _to_raw_bytes(val: bytes | str) -> bytes:
    return bytes.fromhex(val.removeprefix("0x")) if isinstance(val, str) else bytes(val)


def try_live_eth_tester_crosscheck() -> str:
    try:
        from eth_tester import EthereumTester, PyEVMBackend  # type: ignore[import-not-found]
        from eth_tester.exceptions import BackendDistributionNotFound  # type: ignore[import-not-found]
    except ImportError:
        return "stdlib-only (install `eth-tester[py-evm]` to also cross-check local PyEVMBackend)"

    try:
        tester = EthereumTester(PyEVMBackend())
    except BackendDistributionNotFound:
        return "stdlib-only (install `eth-tester[py-evm]` to also cross-check local PyEVMBackend)"

    sender = tester.get_accounts()[0]
    for case in CASES:
        onchain_code = _to_raw_bytes(tester.get_code(case.address))
        if onchain_code != b"":
            raise RuntimeError(f"Expected empty code for {case.address}, got {onchain_code!r}")
        live_out = _to_raw_bytes(
            tester.call({"from": sender, "to": case.address, "data": "0x" + case.calldata.hex()})
        )
        expected_out = prague_vm_eth_call(case.address, case.calldata)
        if live_out != expected_out:
            raise RuntimeError(f"Mismatch on {case.address}: {live_out!r} != {expected_out!r}")
    return "verified against live eth_tester.PyEVMBackend"


def main() -> None:
    if len(HASH_PAYLOAD_CALLDATA) != 100:
        raise RuntimeError(f"Expected 100-byte calldata, got {len(HASH_PAYLOAD_CALLDATA)}")
    full_sha = sha256(HASH_PAYLOAD_CALLDATA).hexdigest()
    engine_note = try_live_eth_tester_crosscheck()

    print(f"Engine check : {engine_note}")
    print(f"0x02 calldata: 100 bytes (4B selector 0xc58b0a4d + 96B ABI-encoded b'ape-precompile')")
    print(f"0x02 SHA-256 : 0x{full_sha}\n")

    header = (
        f"{'Address & role':<30} | {'getCode':<7} | {'eth_call':<19} | "
        f"{'Baseline ff2abfa1':<24} | {'Static allowlist':<24} | {'Patch 528c1886'}"
    )
    print(header)
    print("-" * len(header))
    for case in CASES:
        code_hex = "0x" + prague_vm_get_code(case.address).hex()
        raw = prague_vm_eth_call(case.address, case.calldata)
        raw_disp = "0x" if not raw else f"0x{raw[:6].hex()}… (32B)"
        print(
            f"{case.label:<30} | {code_hex:<7} | {raw_disp:<19} | "
            f"{eval_baseline_ff2abfa1(case):<24} | {eval_static_allowlist(case):<24} | "
            f"{eval_patch_528c1886(case)}"
        )

    print("\nHyperEVM 0x0807 encoding boundary (Refs #2705):")
    print(f"  Standard ABI call (`oraclePx(3)`): 0x{ORACLE_CALLDATA.hex()} ({len(ORACLE_CALLDATA)} bytes, includes 0xc0f0f5ef)")
    print(f"  HyperEVM raw precompile input    : 0x{(3).to_bytes(32, 'big').hex()} (32 bytes, no 4-byte selector)")


if __name__ == "__main__":
    main()
