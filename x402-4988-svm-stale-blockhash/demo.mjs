#!/usr/bin/env node
/**
 * Zero-dependency local reproduction for x402-foundation/x402 PR #4988 (Refs #4578).
 *
 * Models the relevant @x402/svm exact and upto hint-merge and refresh-failure branches
 * across three real git commits (`2756c9c` baseline, `e569d97` commit 1, `22d3472` PR #4988 HEAD)
 * plus the client `resolveBlockhash` (32-byte Base58 check) and `resolveOpenSlot`
 * (slot parsing and u64 upper-bound check) fallback behavior against a local loopback JSON-RPC server.
 *
 * Requirements: Node.js >= 20 (standard library only; no npm install, wallet, or external RPC).
 */

import assert from "node:assert/strict";
import { once } from "node:events";
import http from "node:http";

const BASE58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz";
const BASE58_MAP = new Map([...BASE58_ALPHABET].map((ch, idx) => [ch, idx]));

/** Exact Base58 decoder matching @solana/kit getBase58Encoder().encode(str) byte length checks. */
function decodeBase58(input) {
  if (typeof input !== "string" || input.length === 0) {
    throw new Error("Base58 input must be a non-empty string");
  }
  const bytes = [0];
  for (const ch of input) {
    const val = BASE58_MAP.get(ch);
    if (val === undefined) throw new Error(`Invalid Base58 character: ${ch}`);
    let carry = val;
    for (let j = 0; j < bytes.length; j++) {
      carry += bytes[j] * 58;
      bytes[j] = carry & 0xff;
      carry >>= 8;
    }
    while (carry > 0) {
      bytes.push(carry & 0xff);
      carry >>= 8;
    }
  }
  let leadingOnes = 0;
  while (leadingOnes < input.length && input[leadingOnes] === "1") leadingOnes++;
  const out = new Uint8Array(leadingOnes + (bytes.length === 1 && bytes[0] === 0 && leadingOnes === input.length ? 0 : bytes.length));
  for (let i = 0; i < bytes.length && leadingOnes + i < out.length; i++) {
    out[out.length - 1 - i] = bytes[i];
  }
  return out;
}

function createJsonRpcClient(endpointUrl) {
  async function call(method, params = []) {
    const res = await fetch(endpointUrl, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ jsonrpc: "2.0", id: 1, method, params }),
    });
    const body = await res.json();
    if (body.error) {
      throw new Error(`JSON-RPC ${body.error.code}: ${body.error.message}`);
    }
    return body.result;
  }
  return {
    getLatestBlockhash: () => ({ send: () => call("getLatestBlockhash") }),
    getSlot: (cfg = { commitment: "finalized" }) => ({ send: () => call("getSlot", [cfg]) }),
  };
}

/** Models `resolveBlockhash` in `typescript/packages/mechanisms/svm/src/utils.ts` (L322-351). */
async function resolveBlockhash(rpc, requirements) {
  const provided = requirements.extra?.recentBlockhash;
  if (typeof provided === "string" && provided !== "") {
    try {
      if (decodeBase58(provided).length === 32) {
        const lastValid = requirements.extra?.lastValidBlockHeight;
        let lastValidBlockHeight = 0n;
        if (typeof lastValid === "string" && /^\d+$/.test(lastValid)) {
          lastValidBlockHeight = BigInt(lastValid);
        } else if (typeof lastValid === "number" && Number.isSafeInteger(lastValid) && lastValid >= 0) {
          lastValidBlockHeight = BigInt(lastValid);
        }
        return { blockhash: provided, lastValidBlockHeight };
      }
    } catch {
      // Malformed optional hints are ignored; fall back to RPC below.
    }
  }
  const { value } = await rpc.getLatestBlockhash().send();
  return { blockhash: value.blockhash, lastValidBlockHeight: BigInt(value.lastValidBlockHeight) };
}

/** Models `resolveOpenSlot` in `typescript/packages/mechanisms/svm/src/utils.ts` (L366-396). */
async function resolveOpenSlot(rpc, requirements) {
  const provided = requirements.extra?.recentSlot;
  if (provided !== undefined && provided !== null) {
    try {
      let parsed;
      if (typeof provided === "bigint") {
        parsed = provided;
      } else if (typeof provided === "number") {
        if (!Number.isSafeInteger(provided) || provided < 0) throw new Error("unsafe integer");
        parsed = BigInt(provided);
      } else if (typeof provided === "string" && /^\d+$/.test(provided)) {
        parsed = BigInt(provided);
      } else {
        throw new Error("not unsigned integer");
      }
      if (parsed > (1n << 64n) - 1n) throw new Error("overflows u64");
      return parsed;
    } catch {
      // Malformed optional hints are ignored; fall back to finalized getSlot below.
    }
  }
  const slot = await rpc.getSlot({ commitment: "finalized" }).send();
  return BigInt(slot);
}

/** Models `ExactSvmScheme.enhancePaymentRequirements` (`exact/server/scheme.ts` L128-188). */
async function enhanceExactServer(paymentRequirements, supportedKind, { rpcUrl, version }) {
  const extra = {
    ...paymentRequirements.extra,
    feePayer: supportedKind.extra?.feePayer,
  };
  if (rpcUrl) {
    try {
      const rpc = createJsonRpcClient(rpcUrl);
      const { value } = await rpc.getLatestBlockhash().send();
      extra.recentBlockhash = value.blockhash;
      extra.lastValidBlockHeight = value.lastValidBlockHeight.toString();
    } catch {
      if (version === "e569d97" || version === "22d3472" || version === "upto-2key-trap") {
        delete extra.recentBlockhash;
        delete extra.lastValidBlockHeight;
      }
    }
  }
  return { ...paymentRequirements, extra };
}

/** Models `UptoSvmScheme.enhancePaymentRequirements` (`upto/server/scheme.ts` L212-265). */
async function enhanceUptoServer(paymentRequirements, supportedKind, { rpcUrl, receiverAuthorizer, version }) {
  // DEFAULT_GRACE_PERIOD_SECONDS = 900 in payment-channels/open.ts L121
  const withdrawDelay = Math.max(900, paymentRequirements.maxTimeoutSeconds);
  const extra = {
    ...paymentRequirements.extra,
    ...supportedKind.extra,
    receiverAuthorizer,
    withdrawDelay,
  };
  extra.tokenProgram ??= "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA";

  if (rpcUrl) {
    try {
      const rpc = createJsonRpcClient(rpcUrl);
      const { context, value } = await rpc.getLatestBlockhash().send();
      extra.recentBlockhash = value.blockhash;
      extra.lastValidBlockHeight = value.lastValidBlockHeight.toString();
      extra.recentSlot = context.slot.toString();
    } catch {
      if (version === "upto-2key-trap") {
        delete extra.recentBlockhash;
        delete extra.lastValidBlockHeight;
      } else if (version === "22d3472") {
        delete extra.recentBlockhash;
        delete extra.lastValidBlockHeight;
        delete extra.recentSlot;
      }
    }
  }
  return { ...paymentRequirements, extra };
}

/** Simplified extra-only comparison for this fixture's primitive fields. Excludes core terms and recursive matching. */
function dynamicExtraMatches(requiredExtra, acceptedExtra, dynamicExtraFields) {
  const omit = (obj) =>
    Object.fromEntries(Object.entries(obj ?? {}).filter(([k]) => !dynamicExtraFields.includes(k)));
  const reqFiltered = omit(requiredExtra);
  const accFiltered = omit(acceptedExtra);
  return Object.entries(reqFiltered).every(([k, v]) => accFiltered[k] === v);
}

// Public deterministic fixture constants from @x402/svm specs and tests
const NETWORK = "solana:EtWTRABZaYq6iMfeYKouRu166VU2xqa1";
const USDC_DEVNET = "4zMMC9srt5Ri5X14GAgXhaHii3GnPAEERYPJgZJDncDU";
const PAY_TO = "2wKupLR9q6wXYppw8Gr2NvWxKBUqm4PPJKkQfoxHDBg4";
const FEE_PAYER = "EwWqGE4ZFKLofuestmU4LDdK7XM1N4ALgdZccwYugwGd";
const AUTHORIZER = "GsbwXfJraMomNxBcjK7xK2xQx5MQgQUF2k3wEX2Q9z3w";

const STALE_HASH = "EZ3rST5dvHmbanh75jc4PuLfV96vp9fEYBVeNk4FfM1k";
const STALE_HEIGHT = "12345";
const STALE_SLOT = "12345";

const FRESH_HASH = "4vJ9JU1bJJE96FWSJKvHsmmFADCg4gpZQff4P3bkLKi";
const FRESH_HEIGHT = 67890;
const FRESH_SLOT = 98765;

for (const b58 of [PAY_TO, FEE_PAYER, AUTHORIZER, STALE_HASH, FRESH_HASH]) {
  assert.equal(decodeBase58(b58).length, 32, `Expected 32-byte Base58 value for ${b58}`);
}

const rpcLog = [];
const rpcServer = http.createServer(async (req, res) => {
  let raw = "";
  for await (const chunk of req) raw += chunk;
  const { id, method } = JSON.parse(raw);
  rpcLog.push({ path: req.url, method });

  let payload;
  if (req.url === "/seller-fail") {
    payload = { error: { code: -32000, message: "RPC unavailable" } };
  } else if (method === "getLatestBlockhash") {
    payload = {
      result: {
        context: { slot: FRESH_SLOT },
        value: { blockhash: FRESH_HASH, lastValidBlockHeight: FRESH_HEIGHT },
      },
    };
  } else if (method === "getSlot") {
    payload = { result: FRESH_SLOT };
  } else {
    payload = { error: { code: -32601, message: `Method not found: ${method}` } };
  }

  res.writeHead(200, { "content-type": "application/json" });
  res.end(JSON.stringify({ jsonrpc: "2.0", id, ...payload }));
});

async function runScenario(version, baseUrl) {
  const sellerFailUrl = `${baseUrl}/seller-fail`;
  const buyerOkUrl = `${baseUrl}/buyer-ok`;
  const buyerRpc = createJsonRpcClient(buyerOkUrl);

  const routeExtra = Object.freeze({
    memo: "invoice-42",
    recentBlockhash: STALE_HASH,
    lastValidBlockHeight: STALE_HEIGHT,
  });
  const exactKind = Object.freeze({
    x402Version: 2,
    scheme: "exact",
    network: NETWORK,
    extra: Object.freeze({ feePayer: FEE_PAYER }),
  });
  const uptoKind = Object.freeze({
    x402Version: 2,
    scheme: "upto",
    network: NETWORK,
    extra: Object.freeze({ feePayer: FEE_PAYER, recentSlot: STALE_SLOT }),
  });

  // 1. Exact flow
  rpcLog.length = 0;
  const exact402 = await enhanceExactServer(
    { scheme: "exact", network: NETWORK, amount: "100000", asset: USDC_DEVNET, payTo: PAY_TO, maxTimeoutSeconds: 300, extra: routeExtra },
    exactKind,
    { rpcUrl: sellerFailUrl, version },
  );
  const exactResolved = await resolveBlockhash(buyerRpc, exact402);
  const exactBuyerCalls = rpcLog.filter((c) => c.path === "/buyer-ok").map((c) => c.method);

  // 2. Upto flow (hints split across route and facilitator, matching server.blockhash.test.ts)
  rpcLog.length = 0;
  const upto402 = await enhanceUptoServer(
    { scheme: "upto", network: NETWORK, amount: "100000", asset: USDC_DEVNET, payTo: PAY_TO, maxTimeoutSeconds: 300, extra: routeExtra },
    uptoKind,
    { rpcUrl: sellerFailUrl, receiverAuthorizer: AUTHORIZER, version },
  );
  const uptoResolvedHash = await resolveBlockhash(buyerRpc, upto402);
  const uptoResolvedSlot = await resolveOpenSlot(buyerRpc, upto402);
  const uptoBuyerCalls = rpcLog.filter((c) => c.path === "/buyer-ok").map((c) => c.method);

  return {
    version,
    exact402,
    exactTxHash: exactResolved.blockhash,
    exactBuyerCalls,
    upto402,
    uptoTxHash: uptoResolvedHash.blockhash,
    uptoOpenSlot: uptoResolvedSlot.toString(),
    uptoBuyerCalls,
  };
}

async function main() {
  rpcServer.listen(0, "127.0.0.1");
  await once(rpcServer, "listening");
  const baseUrl = `http://127.0.0.1:${rpcServer.address().port}`;

  try {
    const baseline = await runScenario("2756c9c", baseUrl);
    const commit1 = await runScenario("e569d97", baseUrl);
    const trap2Key = await runScenario("upto-2key-trap", baseUrl);
    const head = await runScenario("22d3472", baseUrl);

    // Baseline 2756c9c: stale hints leak in both exact and upto -> 0 buyer fallback calls
    assert.equal(baseline.exactTxHash, STALE_HASH);
    assert.deepEqual(baseline.exactBuyerCalls, []);
    assert.equal(baseline.uptoTxHash, STALE_HASH);
    assert.equal(baseline.uptoOpenSlot, STALE_SLOT);
    assert.deepEqual(baseline.uptoBuyerCalls, []);

    // Commit 1 e569d97: exact drops 2 keys (1 buyer RPC), upto still leaks 3 keys (0 buyer RPC)
    assert.equal(commit1.exactTxHash, FRESH_HASH);
    assert.deepEqual(commit1.exactBuyerCalls, ["getLatestBlockhash"]);
    assert.deepEqual(commit1.exact402.extra, { memo: "invoice-42", feePayer: FEE_PAYER });
    assert.equal(commit1.uptoTxHash, STALE_HASH);
    assert.equal(commit1.uptoOpenSlot, STALE_SLOT);
    assert.deepEqual(commit1.uptoBuyerCalls, []);

    // Partial 2-key upto trap: blockhash refreshes, but independent recentSlot stays stale!
    assert.equal(trap2Key.uptoTxHash, FRESH_HASH);
    assert.equal(trap2Key.uptoOpenSlot, STALE_SLOT);
    assert.deepEqual(trap2Key.uptoBuyerCalls, ["getLatestBlockhash"]);

    // PR #4988 HEAD 22d3472: exact drops 2 keys, upto drops all 3 keys -> full buyer fallback
    assert.equal(head.exactTxHash, FRESH_HASH);
    assert.deepEqual(head.exactBuyerCalls, ["getLatestBlockhash"]);
    assert.equal("recentBlockhash" in head.upto402.extra, false);
    assert.equal("lastValidBlockHeight" in head.upto402.extra, false);
    assert.equal("recentSlot" in head.upto402.extra, false);
    assert.equal(head.upto402.extra.memo, "invoice-42");
    assert.equal(head.upto402.extra.feePayer, FEE_PAYER);
    assert.equal(head.upto402.extra.receiverAuthorizer, AUTHORIZER);
    assert.equal(head.upto402.extra.withdrawDelay, 900);
    assert.equal(head.uptoTxHash, FRESH_HASH);
    assert.equal(head.uptoOpenSlot, String(FRESH_SLOT));
    assert.deepEqual(head.uptoBuyerCalls, ["getLatestBlockhash", "getSlot"]);

    // Boundary 1: When no seller rpcUrl is configured, caller-supplied hints remain intact
    rpcLog.length = 0;
    const noRpcQuote = await enhanceExactServer(
      {
        scheme: "exact",
        network: NETWORK,
        amount: "100000",
        asset: USDC_DEVNET,
        payTo: PAY_TO,
        maxTimeoutSeconds: 300,
        extra: Object.freeze({ memo: "invoice-42", recentBlockhash: STALE_HASH, lastValidBlockHeight: STALE_HEIGHT }),
      },
      { x402Version: 2, scheme: "exact", network: NETWORK, extra: { feePayer: FEE_PAYER } },
      { rpcUrl: undefined, version: "22d3472" },
    );
    assert.equal(rpcLog.length, 0);
    assert.equal(noRpcQuote.extra.recentBlockhash, STALE_HASH);
    assert.equal(noRpcQuote.extra.lastValidBlockHeight, STALE_HEIGHT);

    // Boundary 2: dynamicExtraFields prevent echo-matching rejection when RPC recovers on retry
    const recoveredUpto = await enhanceUptoServer(
      { scheme: "upto", network: NETWORK, amount: "100000", asset: USDC_DEVNET, payTo: PAY_TO, maxTimeoutSeconds: 300, extra: { memo: "invoice-42" } },
      { x402Version: 2, scheme: "upto", network: NETWORK, extra: { feePayer: FEE_PAYER } },
      { rpcUrl: `${baseUrl}/buyer-ok`, receiverAuthorizer: AUTHORIZER, version: "22d3472" },
    );
    const uptoDynamicFields = ["recentBlockhash", "lastValidBlockHeight", "recentSlot"];
    assert.equal(dynamicExtraMatches(recoveredUpto.extra, head.upto402.extra, uptoDynamicFields), true);
    assert.equal(dynamicExtraMatches(head.upto402.extra, recoveredUpto.extra, uptoDynamicFields), true);
    assert.equal(
      dynamicExtraMatches(recoveredUpto.extra, { ...head.upto402.extra, memo: "tampered" }, uptoDynamicFields),
      false,
    );

    console.log("x402 PR #4988 local reproduction (loopback JSON-RPC, zero dependencies)");
    console.log("Seller RPC  : POST /seller-fail -> -32000 RPC unavailable (modeled 402 quote, RPC HTTP status 200)");
    console.log(`Prefilled   : hash=${STALE_HASH.slice(0, 8)}... height=${STALE_HEIGHT} slot=${STALE_SLOT} memo=invoice-42`);
    console.log(`Buyer RPC   : hash=${FRESH_HASH.slice(0, 8)}... height=${FRESH_HEIGHT} slot=${FRESH_SLOT}\n`);

    const rows = [
      ["1. Baseline 2756c9c", baseline],
      ["2. Commit 1 e569d97 (exact only)", commit1],
      ["3. Partial 2-key upto trap", trap2Key],
      ["4. PR #4988 HEAD 22d3472", head],
    ];
    console.log(
      [
        "Variant".padEnd(33),
        "exact buyer RPC".padEnd(20),
        "exact blockhash".padEnd(16),
        "upto buyer RPC".padEnd(30),
        "upto blockhash / openSlot",
      ].join(" | "),
    );
    console.log("-".repeat(130));
    for (const [label, r] of rows) {
      console.log(
        [
          label.padEnd(33),
          (r.exactBuyerCalls.join("+") || "0 (skipped)").padEnd(20),
          `${r.exactTxHash.slice(0, 10)}...`.padEnd(16),
          (r.uptoBuyerCalls.join("+") || "0 (skipped)").padEnd(30),
          `${r.uptoTxHash.slice(0, 10)}... / ${r.uptoOpenSlot}`,
        ].join(" | "),
      );
    }
    console.log("\nAll assertions passed (frozen inputs untouched, withdrawDelay=900, no-rpcUrl passthrough intact, dynamic-field omission verified for this flat fixture).");
  } finally {
    rpcServer.close();
    rpcServer.closeAllConnections();
  }
}

main().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
