#!/usr/bin/env node
/**
 * Zero-dependency Node.js reproduction for NomicFoundation/hardhat#8961 (Closes #6642).
 *
 * Uses simulated EDR test results to model the relevant subset of Hardhat 3.25.0's two-layer
 * Solidity test failure summary logic (`reporter.ts` L267-280 + `solidity-test/stack-trace-solidity-errors.ts`
 * L36-70 + `hardhat-utils/panic-errors.ts`), verifies why ignoring either diagnostic source breaks a
 * distinct class of Solidity reverts, and proves order-independent test-name pairing across all
 * 5! = 120 simulated result permutations.
 */

import assert from "node:assert/strict";
import { stripVTControlCharacters } from "node:util";

// StackTraceEntryType subset from Hardhat 3 (`solidity-stack-trace.ts`)
const StackTraceEntryType = Object.freeze({
  UNRECOGNIZED_FUNCTION_WITHOUT_FALLBACK_ERROR: "UNRECOGNIZED_FUNCTION_WITHOUT_FALLBACK_ERROR",
  REVERT_ERROR: "REVERT_ERROR",
  PANIC_ERROR: "PANIC_ERROR",
  CUSTOM_ERROR: "CUSTOM_ERROR",
});

function panicErrorCodeToReason(errorCode) {
  switch (errorCode) {
    case 0x1n:
      return "Assertion error";
    case 0x11n:
      return "Arithmetic operation overflowed outside of an unchecked block";
    case 0x12n:
      return "Division or modulo division by zero";
    default:
      return undefined;
  }
}

function panicErrorCodeToMessage(errorCode) {
  const hex = `0x${errorCode.toString(16)}`;
  const reason = panicErrorCodeToReason(errorCode);
  return reason !== undefined
    ? `reverted with panic code ${hex} (${reason})`
    : `reverted with unknown panic code ${hex}`;
}

/**
 * Equivalent subset for these five fixtures from `packages/hardhat/src/internal/builtin-plugins/solidity-test/stack-trace-solidity-errors.ts`
 * (pinned to base commit 6a36d9e89e9188354b9ff0ba7f4b1a408d4ad7a6).
 */
function getMessageFromLastStackTraceEntry(entry) {
  switch (entry.type) {
    case StackTraceEntryType.UNRECOGNIZED_FUNCTION_WITHOUT_FALLBACK_ERROR:
      return "Function selector was not recognized and there's no fallback function";
    case StackTraceEntryType.REVERT_ERROR:
      // Intentionally returns undefined so reporter.ts falls back to clean `failure.reason`!
      return undefined;
    case StackTraceEntryType.PANIC_ERROR:
      return panicErrorCodeToMessage(entry.errorCode);
    case StackTraceEntryType.CUSTOM_ERROR:
      return entry.message;
    default:
      return undefined;
  }
}

/**
 * Equivalent two-layer summary formatter subset from `packages/hardhat/src/internal/builtin-plugins/solidity-test/reporter.ts` (L255-280).
 */
function formatFailureSummary(failures, { enableLayer1 = true, enableLayer2 = true } = {}) {
  let failureOutput = "\n";
  let failureIndex = 1;

  for (const { contractName, testResult: failure } of failures) {
    if (failureIndex > 1) failureOutput += "\n";
    failureOutput += `  ${failureIndex}) ${contractName}#${failure.name}\n`;
    failureIndex++;

    const stackTrace = failure.stackTrace();
    let reason;
    if (enableLayer1 && stackTrace?.kind === "StackTrace") {
      reason = getMessageFromLastStackTraceEntry(
        stackTrace.entries[stackTrace.entries.length - 1],
      );
    }
    if (reason === undefined || reason === "") {
      if (enableLayer2) {
        reason =
          failure.reason?.startsWith("FFI is disabled") === true
            ? "FFI is disabled; set `test.solidity.ffi` to `true` in your Hardhat config to allow tests to call external commands"
            : (failure.reason ?? "Unknown error");
      } else {
        reason = "Unknown error";
      }
    }
    // Wrap in ANSI red exactly like Hardhat's reporter (`colorize("red", ...)`)
    failureOutput += `    \x1b[31mError: ${reason}\x1b[39m\n`;
  }
  return failureOutput;
}

/**
 * Order-independent parser from PR #8961 (`revert-reasons.ts` L25-31 @ 47207900).
 */
function parseReasonsByName(rawAnsiFailureOutput) {
  const output = stripVTControlCharacters(rawAnsiFailureOutput);
  return Object.fromEntries(
    Array.from(
      output.matchAll(/RevertReasonsTest#(\w+)\(\)\s+Error: (.+)/g),
      ([, name, reason]) => [name, reason],
    ),
  );
}

// ABI-encoded `UnknownError(uint256)` with arg 42: selector keccak256("UnknownError(uint256)")[0..4] = 0x9c91ceee
const UNKNOWN_ERROR_HEX =
  "0x9c91ceee000000000000000000000000000000000000000000000000000000000000002a";

const FIVE_FIXTURE_FAILURES = [
  {
    contractName: "RevertReasonsTest",
    returnDataHex: "0x08c379a0... (Error(string))",
    testResult: {
      name: "testReasonString()",
      reason: "insufficient balance",
      stackTrace: () => ({
        kind: "StackTrace",
        entries: [{ type: StackTraceEntryType.REVERT_ERROR }],
      }),
    },
  },
  {
    contractName: "RevertReasonsTest",
    returnDataHex: "0x4e487b71...01 (Panic(uint256))",
    testResult: {
      name: "testPanic()",
      reason: "panic: assertion failed (0x01)",
      stackTrace: () => ({
        kind: "StackTrace",
        entries: [{ type: StackTraceEntryType.PANIC_ERROR, errorCode: 0x1n }],
      }),
    },
  },
  {
    contractName: "RevertReasonsTest",
    returnDataHex: "0xcf479181... (68B InsufficientBalance)",
    testResult: {
      name: "testCustomError()",
      reason: "InsufficientBalance(2, 5)",
      stackTrace: () => ({
        kind: "StackTrace",
        entries: [
          {
            type: StackTraceEntryType.CUSTOM_ERROR,
            message: "reverted with custom error 'InsufficientBalance(2, 5)'",
          },
        ],
      }),
    },
  },
  {
    contractName: "RevertReasonsTest",
    returnDataHex: `${UNKNOWN_ERROR_HEX.slice(0, 14)}...002a (36B)`,
    testResult: {
      name: "testUnknownCustomError()",
      reason: "custom error 0x9c91ceee: " + "\0".repeat(31) + "*",
      stackTrace: () => ({
        kind: "StackTrace",
        entries: [
          {
            type: StackTraceEntryType.CUSTOM_ERROR,
            message: `reverted with an unrecognized custom error (return data: ${UNKNOWN_ERROR_HEX})`,
          },
        ],
      }),
    },
  },
  {
    contractName: "RevertReasonsTest",
    returnDataHex: "0x (0 bytes)",
    testResult: {
      name: "testUnknownSelector()",
      reason: "EvmError: Revert",
      stackTrace: () => ({
        kind: "StackTrace",
        entries: [{ type: StackTraceEntryType.UNRECOGNIZED_FUNCTION_WITHOUT_FALLBACK_ERROR }],
      }),
    },
  },
];

const EXPECTED_REASONS = {
  testReasonString: "insufficient balance",
  testPanic: "reverted with panic code 0x1 (Assertion error)",
  testCustomError: "reverted with custom error 'InsufficientBalance(2, 5)'",
  testUnknownCustomError: `reverted with an unrecognized custom error (return data: ${UNKNOWN_ERROR_HEX})`,
  testUnknownSelector: "Function selector was not recognized and there's no fallback function",
};

function permutations(arr) {
  if (arr.length <= 1) return [arr];
  const out = [];
  for (let i = 0; i < arr.length; i++) {
    const rest = [...arr.slice(0, i), ...arr.slice(i + 1)];
    for (const p of permutations(rest)) out.push([arr[i], ...p]);
  }
  return out;
}

console.log("=== NomicFoundation/hardhat #8961: Two-Layer EDR Solidity Failure Summary ===");
for (const item of FIVE_FIXTURE_FAILURES) {
  const f = item.testResult;
  const st = f.stackTrace();
  const l1 = getMessageFromLastStackTraceEntry(st.entries[st.entries.length - 1]);
  const winner = l1 !== undefined && l1 !== "" ? "Layer 1 (stack frame)" : "Layer 2 (failure.reason)";
  const finalMsg = l1 !== undefined && l1 !== "" ? l1 : f.reason;
  console.log(
    `- ${f.name.padEnd(25)} | data: ${item.returnDataHex.padEnd(32)} | ${winner.padEnd(24)} -> ${finalMsg}`,
  );
}

// 1. Verify full two-layer pipeline across all 5! = 120 execution orders
const allPerms = permutations(FIVE_FIXTURE_FAILURES);
assert.equal(allPerms.length, 120);
for (const perm of allPerms) {
  const summary = formatFailureSummary(perm);
  const parsed = parseReasonsByName(summary);
  assert.deepEqual(parsed, EXPECTED_REASONS);
}
console.log("\n[PASS] All 120 (5!) simulated result permutations parse to exact expected reasons.");

// 2. Negative mutation #1: ignore stack-trace messages (Layer 1 disabled) -> missing() degrades to "EvmError: Revert"
const withoutLayer1 = parseReasonsByName(
  formatFailureSummary(FIVE_FIXTURE_FAILURES, { enableLayer1: false, enableLayer2: true }),
);
assert.equal(withoutLayer1.testUnknownSelector, "EvmError: Revert");
assert.notDeepEqual(withoutLayer1, EXPECTED_REASONS);
console.log(
  `[PASS] Mutation #1 (ignore Layer 1 stack-trace lookup): testUnknownSelector degrades to "${withoutLayer1.testUnknownSelector}" -> caught!`,
);

// 3. Negative mutation #2: ignore failure.reason (keep default "Unknown error" fallback) -> revert("...") degrades to "Unknown error"
const withoutLayer2 = parseReasonsByName(
  formatFailureSummary(FIVE_FIXTURE_FAILURES, { enableLayer1: true, enableLayer2: false }),
);
assert.equal(withoutLayer2.testReasonString, "Unknown error");
assert.notDeepEqual(withoutLayer2, EXPECTED_REASONS);
console.log(
  `[PASS] Mutation #2 (ignore failure.reason, keep default fallback): testReasonString degrades to "${withoutLayer2.testReasonString}" -> caught!`,
);
console.log("ALL CHECKS PASSED");
