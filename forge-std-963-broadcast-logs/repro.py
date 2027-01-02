#!/usr/bin/env python3
"""Zero-dependency reproduction for foundry-rs/forge-std PR #963.

Demonstrates why untyped `vm.parseJson` decoding into `RawReceipt` / `RawReceiptLog`
succeeds on empty-log deployment receipts yet reverts on current Forge broadcast receipts
that emit events:
  1. Alphabetical key tuple shift: `blockTimestamp` sorts between `blockNumber` and `data`,
     pushing `data` -> `logIndex` and `logIndex` (bytes) -> `bool removed`.
  2. Hex-length type inference: untyped `vm.parseJson` infers 32-byte hex `data` (a single
     ABI word such as `uint256(42)`) as static `bytes32` (and 20-byte hex as `address`),
     whereas `RawReceiptLog.data` expects dynamic `bytes`.

Also models PR #963's named `vm.parseJsonType` / `vm.parseJsonTypeArray` schema path and,
if `forge` is installed locally, runs the self-contained Solidity test suite offline.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CURRENT_FIXTURE = ROOT / "fixtures" / "broadcast-receipts.json"
LEGACY_FIXTURE = ROOT / "fixtures" / "legacy-receipt.json"

# Positional slots of `StdCheatsSafe.RawReceiptLog` (alphabetical order of legacy 10 keys)
RAW_RECEIPT_LOG_SLOTS: list[tuple[str, str]] = [
    ("logAddress", "address"),
    ("blockHash", "bytes32"),
    ("blockNumber", "bytes"),
    ("data", "bytes"),
    ("logIndex", "bytes"),
    ("removed", "bool"),
    ("topics", "bytes32[]"),
    ("transactionHash", "bytes32"),
    ("transactionIndex", "bytes"),
    ("transactionLogIndex", "bytes"),
]

RAW_RECEIPT_SLOTS: list[tuple[str, str]] = [
    ("blockHash", "bytes32"),
    ("blockNumber", "bytes"),
    ("contractAddress", "address"),
    ("cumulativeGasUsed", "bytes"),
    ("effectiveGasPrice", "bytes"),
    ("from", "address"),
    ("gasUsed", "bytes"),
    ("logs", "RawReceiptLog[]"),
    ("logsBloom", "bytes"),
    ("status", "bytes"),
    ("to", "address"),
    ("transactionHash", "bytes32"),
    ("transactionIndex", "bytes"),
]


def infer_untyped_parse_json_kind(val: object) -> str:
    """Models Foundry's untyped `vm.parseJson` type inference for receipt/log fields."""
    if val is None:
        return "null_word32"  # 32 zero bytes -> decodes cleanly as address(0) or bytes32(0)
    if isinstance(val, bool):
        return "bool"
    if isinstance(val, list):
        return "array"
    if isinstance(val, str) and val.startswith("0x"):
        hex_body = val[2:]
        if len(hex_body) % 2 == 0 and all(c in "0123456789abcdefABCDEF" for c in hex_body):
            if len(hex_body) == 40:
                return "address"
            if len(hex_body) == 64:
                return "bytes32"
        return "bytes"
    return "string"


def slot_compatible(inferred: str, expected_solidity_type: str) -> bool:
    if expected_solidity_type == "address":
        return inferred in {"address", "null_word32"}
    if expected_solidity_type == "bytes32":
        return inferred in {"bytes32", "null_word32"}
    if expected_solidity_type == "bool":
        return inferred == "bool"
    if expected_solidity_type == "bytes":
        # Static 20-byte (`address`) or 32-byte (`bytes32`) slot has NO dynamic offset pointer!
        return inferred == "bytes"
    if expected_solidity_type in {"bytes32[]", "RawReceiptLog[]"}:
        return inferred == "array"
    return False


def simulate_baseline_decode_receipt(receipt: dict[str, object]) -> tuple[bool, str]:
    sorted_keys = sorted(receipt.keys())
    if len(sorted_keys) < len(RAW_RECEIPT_SLOTS):
        return False, f"Revert: receipt has {len(sorted_keys)} keys, need >= {len(RAW_RECEIPT_SLOTS)}"

    for idx, (field_name, sol_type) in enumerate(RAW_RECEIPT_SLOTS):
        json_key = sorted_keys[idx]
        val = receipt[json_key]
        kind = infer_untyped_parse_json_kind(val)
        if not slot_compatible(kind, sol_type):
            return False, f"ABI mismatch at receipt slot {idx} ({field_name}: {sol_type}) <- key '{json_key}' ({kind})"
        if sol_type == "RawReceiptLog[]":
            assert isinstance(val, list)
            for log_idx, log_obj in enumerate(val):
                ok, reason = simulate_baseline_decode_log(log_obj, log_idx)
                if not ok:
                    return False, reason

    trailing = sorted_keys[len(RAW_RECEIPT_SLOTS):]
    suffix = f" (trailing key {trailing} ignored after slot 12)" if trailing else ""
    return True, f"OK: logs={len(receipt['logs'])}{suffix}"  # type: ignore[arg-type]


def simulate_baseline_decode_log(log_obj: dict[str, object], log_idx: int) -> tuple[bool, str]:
    sorted_keys = sorted(log_obj.keys())
    if len(sorted_keys) < len(RAW_RECEIPT_LOG_SLOTS):
        return False, f"Revert at logs[{log_idx}]: {len(sorted_keys)} keys < 10 slots"

    for slot_i, (field_name, sol_type) in enumerate(RAW_RECEIPT_LOG_SLOTS):
        json_key = sorted_keys[slot_i]
        kind = infer_untyped_parse_json_kind(log_obj[json_key])
        if not slot_compatible(kind, sol_type):
            return (
                False,
                f"ABI mismatch at logs[{log_idx}] slot {slot_i} (expected `{sol_type} {field_name}`): "
                f"got key `{json_key}` inferred as `{kind}`",
            )
    return True, "OK"


def needs_named_log_decoding_single(receipt: dict[str, object]) -> bool:
    logs = receipt.get("logs")
    return isinstance(logs, list) and len(logs) > 0 and "transactionLogIndex" not in logs[0]


def needs_named_log_decoding_array(receipts: list[dict[str, object]]) -> bool:
    first_logs = [r["logs"][0] for r in receipts if isinstance(r.get("logs"), list) and len(r["logs"]) > 0]
    return len(first_logs) > 0 and not any("transactionLogIndex" in lg for lg in first_logs)


def parse_nullable_address(raw_val: object) -> str:
    stringified = "null" if raw_val is None else str(raw_val)
    return "0x" + "0" * 40 if stringified == "null" else stringified.lower()


def decode_receipt_pr963(receipt: dict[str, object], use_named: bool) -> dict[str, object]:
    if not use_named:
        ok, reason = simulate_baseline_decode_receipt(receipt)
        if not ok:
            raise RuntimeError(reason)
        logs_in = receipt["logs"]  # type: ignore[assignment]
        return {
            "to": parse_nullable_address(receipt["to"]),
            "contractAddress": parse_nullable_address(receipt["contractAddress"]),
            "status": int(str(receipt["status"]), 16),
            "logs": [
                {
                    "data_len": (len(str(lg["data"])) - 2) // 2,
                    "logIndex": int(str(lg["logIndex"]), 16),
                    "transactionLogIndex": int(str(lg["transactionLogIndex"]), 16),
                }
                for lg in logs_in
            ],
        }

    logs_in = receipt["logs"]  # type: ignore[assignment]
    decoded_logs = []
    for pos, lg in enumerate(logs_in):
        raw_data = bytes.fromhex(str(lg["data"])[2:])
        decoded_logs.append(
            {
                "address": str(lg["address"]).lower(),
                "data_bytes": raw_data,
                "data_len": len(raw_data),
                "logIndex": int(str(lg["logIndex"]), 16),
                "transactionIndex": int(str(lg["transactionIndex"]), 16),
                "transactionLogIndex": pos,
            }
        )
    return {
        "to": parse_nullable_address(receipt["to"]),
        "contractAddress": parse_nullable_address(receipt["contractAddress"]),
        "status": int(str(receipt["status"]), 16),
        "gasUsed": int(str(receipt["gasUsed"]), 16),
        "cumulativeGasUsed": int(str(receipt["cumulativeGasUsed"]), 16),
        "logs": decoded_logs,
    }


def try_live_forge_crosscheck() -> str:
    forge_bin = shutil.which("forge")
    if not forge_bin:
        candidate = Path.home() / ".foundry" / "bin" / "forge"
        if candidate.is_file() and os.access(candidate, os.X_OK):
            forge_bin = str(candidate)
    if not forge_bin:
        return "stdlib-only (install Foundry `forge` to also run the Solidity cheatcode suite)"

    ver_proc = subprocess.run([forge_bin, "--version"], cwd=ROOT, capture_output=True, text=True)
    ver_line = (ver_proc.stdout.splitlines() or ["forge"])[0].strip()

    proc = subprocess.run(
        [forge_bin, "test", "--offline"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Live `forge test --offline` failed:\n{proc.stdout}\n{proc.stderr}")
    summary_line = next((ln.strip() for ln in proc.stdout.splitlines() if "Suite result:" in ln), "Solidity suite passed")
    return f"verified with live `{ver_line}` (`forge test --offline`: {summary_line})"


def main() -> None:
    current = json.loads(CURRENT_FIXTURE.read_text(encoding="utf-8"))["receipts"]
    legacy = json.loads(LEGACY_FIXTURE.read_text(encoding="utf-8"))["receipts"]

    # 1. Baseline 429be6ed on current broadcast-receipts.json
    ok0, msg0 = simulate_baseline_decode_receipt(current[0])
    ok1, msg1 = simulate_baseline_decode_receipt(current[1])
    assert ok0 is True, msg0
    # In logs[0], `blockTimestamp` shifts into slot 3 (`bytes data`), pushing 32B `data` (`bytes32`) into slot 4 (`bytes logIndex`)
    assert ok1 is False and "slot 4" in msg1, msg1

    # 1b. Pure alphabetical shift (even on `logs[1]` where `data: "0x"` is dynamic `bytes`):
    # `blockTimestamp` -> slot 3 (`data`), `data` -> slot 4 (`logIndex`), `logIndex` (`bytes`) -> slot 5 (`bool removed`)!
    ok_shift, msg_shift = simulate_baseline_decode_log(current[1]["logs"][1], 1)
    assert ok_shift is False and "slot 5" in msg_shift and "removed" in msg_shift, msg_shift

    # 2. Pure 32-byte inference trap: even with exact 10 legacy keys (no `blockTimestamp`, explicit `transactionLogIndex`),
    # 32-byte `data` (uint256(42)) is inferred by untyped `vm.parseJson` as static `bytes32` instead of dynamic `bytes`!
    aligned_32b_log = dict(current[1]["logs"][0])
    del aligned_32b_log["blockTimestamp"]
    aligned_32b_log["transactionLogIndex"] = "0x0"
    ok_aligned, msg_aligned = simulate_baseline_decode_log(aligned_32b_log, 0)
    assert ok_aligned is False and "slot 3" in msg_aligned and "inferred as `bytes32`" in msg_aligned, msg_aligned

    # 3. PR #963 named schema decoding on current & legacy fixtures
    use_named_all = needs_named_log_decoding_array(current)
    assert use_named_all is True
    r0 = decode_receipt_pr963(current[0], needs_named_log_decoding_single(current[0]))
    r1 = decode_receipt_pr963(current[1], needs_named_log_decoding_single(current[1]))
    assert r0["contractAddress"] == r1["to"] == "0x5fbdb2315678afecb367f032d93f642f64180aa3"
    assert r1["gasUsed"] == 24165 and r1["cumulativeGasUsed"] == 48330
    logs1 = r1["logs"]  # type: ignore[assignment]
    assert int.from_bytes(logs1[0]["data_bytes"], "big") == 42 and logs1[0]["data_len"] == 32
    assert logs1[1]["data_bytes"] == b"" and logs1[1]["data_len"] == 0
    assert [(lg["logIndex"], lg["transactionLogIndex"]) for lg in logs1] == [(2, 0), (3, 1)]

    # Legacy receipt with explicit transactionLogIndex stays on legacy path
    assert needs_named_log_decoding_array(legacy) is False
    leg0 = decode_receipt_pr963(legacy[0], False)
    assert leg0["logs"][0]["data_len"] == 96 and leg0["logs"][0]["transactionLogIndex"] == 0  # type: ignore[index]

    engine_note = try_live_forge_crosscheck()

    print("foundry-rs/forge-std PR #963 — Broadcast Receipt Log Decoding Verification")
    print("=" * 78)
    print(f"1. readReceipt(path, 0) [deploy, 0 logs]   | Base 429be6ed -> {msg0}")
    print(f"2. readReceipt(path, 1) [call, 2 logs]     | Base 429be6ed -> {msg1}")
    print(f"3. Shift alone (logs[1], data='0x')        | Base 429be6ed -> {msg_shift}")
    print(f"4. 10 legacy keys + 32B uint256(42) data   | Untyped JSON  -> {msg_aligned}")
    print(
        "5. PR #963 named parseJsonType(Array)      | Patch 89eea0a8 -> "
        f"logs[0]=(32B val=42, logIndex={logs1[0]['logIndex']}, txLogIndex={logs1[0]['transactionLogIndex']}), "
        f"logs[1]=(0B, logIndex={logs1[1]['logIndex']}, txLogIndex={logs1[1]['transactionLogIndex']})"
    )
    print(
        "6. Legacy receipt (explicit txLogIndex)    | Patch 89eea0a8 -> "
        "preserved original decoder (96B dynamic data, txLogIndex=0)"
    )
    print("-" * 78)
    print(f"Engine check : {engine_note}")


if __name__ == "__main__":
    main()
