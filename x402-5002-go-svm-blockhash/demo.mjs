#!/usr/bin/env node
/**
 * Zero-dependency local reproduction for x402-foundation/x402 PR #5002:
 * "fix(svm): drop stale blockhash hints on Go server RPC failures"
 *
 * Provenance note:
 * - Boots a local JSON-RPC HTTP stub (`node:http` on 127.0.0.1, with automatic in-memory
 *   dispatch fallback if run inside a sandbox that restricts local TCP port binding).
 * - Models the selected failure cases (`rpc_error`, `result: null`, `result.value: null`),
 *   buyer hint fallback (`recentBlockhash` & `recentSlot`), and direct-call `Extra` map-sharing
 *   behavior from Go 1.26.10 / `solana-go v1.23.0` (omitting full Solana transaction encoding
 *   and `getAccountInfo`; `naive_delete_no_clone` is a synthetic counterfactual variant).
 */

import assert from "node:assert/strict";
import http from "node:http";

const STALE_HASH = "5Tx8F3jgSHx21CbtjwmdaKPLM5tWmreWAnPrbqHomSJF";
const FRESH_HASH = "4vJ9JU1bJJE96FWSJKvHsmmFADCg4gpZQff4P3bkLKi";
const FEE_PAYER = "EwWqGE4ZFKLofuestmU4LDdK7XM1N4ALgdZccwYugwGd";
const AUTHORIZER = "GsbwXfJraMomNxBcjK7xK2xQx5MQgQUF2k3wEX2Q9z3w";

function buildRpcReply(sellerMode, pathname, body) {
  if (pathname === "/seller") {
    if (sellerMode === "success_call1") {
      return {
        jsonrpc: "2.0",
        id: body.id,
        result: {
          context: { slot: 100 },
          value: { blockhash: STALE_HASH, lastValidBlockHeight: 200 },
        },
      };
    }
    if (sellerMode === "rpc_error") {
      return {
        jsonrpc: "2.0",
        id: body.id,
        error: { code: -32000, message: "blockhash unavailable" },
      };
    }
    if (sellerMode === "null_result") {
      return { jsonrpc: "2.0", id: body.id, result: null };
    }
    if (sellerMode === "null_value") {
      return {
        jsonrpc: "2.0",
        id: body.id,
        result: { context: { slot: 98765 }, value: null },
      };
    }
  } else if (pathname === "/buyer") {
    if (body.method === "getLatestBlockhash") {
      return {
        jsonrpc: "2.0",
        id: body.id,
        result: {
          context: { slot: 98765 },
          value: { blockhash: FRESH_HASH, lastValidBlockHeight: 67890 },
        },
      };
    }
    if (body.method === "getSlot") {
      return { jsonrpc: "2.0", id: body.id, result: 98765 };
    }
  }
  return { jsonrpc: "2.0", id: body.id, error: { code: -32601, message: "method not found" } };
}

function startLocalJsonRpc() {
  let sellerMode = "rpc_error";
  const callLog = [];

  const server = http.createServer((req, res) => {
    let raw = "";
    req.on("data", (chunk) => {
      raw += chunk;
    });
    req.on("end", () => {
      const body = JSON.parse(raw);
      callLog.push(`${req.url}:${body.method}`);
      const payload = buildRpcReply(sellerMode, req.url, body);
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify(payload));
    });
  });

  return new Promise((resolve, reject) => {
    server.once("error", (err) => {
      if (err && (err.code === "EPERM" || err.code === "EACCES")) {
        resolve({
          transport: "in-memory JSON-RPC stub (TCP listen restricted by sandbox)",
          baseUrl: "http://127.0.0.1:0",
          async post(url, method) {
            const pathname = new URL(url).pathname;
            callLog.push(`${pathname}:${method}`);
            return buildRpcReply(sellerMode, pathname, { id: 1, method });
          },
          setSellerMode(mode) {
            sellerMode = mode;
          },
          resetCalls() {
            callLog.length = 0;
          },
          getCalls() {
            return [...callLog];
          },
          async close() {},
        });
        return;
      }
      reject(err);
    });

    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address();
      resolve({
        transport: `live local node:http JSON-RPC (127.0.0.1:${port})`,
        baseUrl: `http://127.0.0.1:${port}`,
        async post(url, method) {
          const res = await fetch(url, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              jsonrpc: "2.0",
              id: 1,
              method,
              params: [{ commitment: "finalized" }],
            }),
          });
          return await res.json();
        },
        setSellerMode(mode) {
          sellerMode = mode;
        },
        resetCalls() {
          callLog.length = 0;
        },
        getCalls() {
          return [...callLog];
        },
        close() {
          return new Promise((r) => server.close(r));
        },
      });
    });
  });
}

/**
 * Models `github.com/gagliardetto/solana-go` v1.23.0 `Client.GetLatestBlockhash`:
 * - JSON-RPC `error` -> `{ out: null, err: Error(...) }`
 * - HTTP 200 `{"result": null}` -> `{ out: null, err: null }`
 * - HTTP 200 `{"result": {"value": null}}` -> `{ out: { Context, Value: null }, err: null }`
 */
async function solanaGoGetLatestBlockhash(rpc, rpcUrl) {
  const wire = await rpc.post(rpcUrl, "getLatestBlockhash");
  if (wire.error) {
    return { out: null, err: new Error(`RPC ${wire.error.code}: ${wire.error.message}`) };
  }
  if (wire.result === null || wire.result === undefined) {
    return { out: null, err: null };
  }
  const value = wire.result.value === null || wire.result.value === undefined
    ? null
    : {
        Blockhash: wire.result.value.blockhash,
        LastValidBlockHeight: String(wire.result.value.lastValidBlockHeight),
      };
  return {
    out: {
      Context: { Slot: String(wire.result.context?.slot ?? 0) },
      Value: value,
    },
    err: null,
  };
}

class NilPointerPanic extends Error {
  constructor(detail) {
    super(`runtime error: invalid memory address or nil pointer dereference (${detail})`);
    this.name = "NilPointerPanic";
  }
}

/**
 * Models `ExactSvmScheme.EnhancePaymentRequirements` (`go/mechanisms/svm/exact/server/scheme.go`).
 * Passing `requirements` by value in Go copies the struct fields while `Extra` still references
 * the same underlying map unless cloned with `maps.Clone`.
 */
async function enhanceExactServer(rpc, variant, rpcUrl, requirements, supportedKind) {
  const reqCopy = { ...requirements }; // Go struct value copy: reqCopy.Extra === requirements.Extra
  if (!reqCopy.Extra) {
    reqCopy.Extra = {};
  } else if (variant === "pr_5002" && rpcUrl) {
    // exact/server/scheme.go L241-244: maps.Clone when Extra != nil and RPC is configured
    reqCopy.Extra = { ...reqCopy.Extra };
  }

  if (supportedKind.Extra && Object.hasOwn(supportedKind.Extra, "feePayer")) {
    reqCopy.Extra.feePayer = supportedKind.Extra.feePayer;
  }

  if (rpcUrl) {
    const { out: latestBlockhash, err } = await solanaGoGetLatestBlockhash(rpc, rpcUrl);
    if (variant === "base_3b0b1d77") {
      // Base L349: only checked `if err != nil` and returned without deleting stale hints!
      if (err !== null) {
        return reqCopy;
      }
      if (latestBlockhash === null) throw new NilPointerPanic("latestBlockhash.Value");
      if (latestBlockhash.Value === null) throw new NilPointerPanic("latestBlockhash.Value.Blockhash");
    } else if (variant === "naive_delete_no_clone" || variant === "pr_5002") {
      // PR #5002 L352-356: guard err, outer result, and inner Value; delete both hints
      if (err !== null || latestBlockhash === nilCheck(latestBlockhash) || latestBlockhash.Value === null) {
        delete reqCopy.Extra.recentBlockhash;
        delete reqCopy.Extra.lastValidBlockHeight;
        return reqCopy;
      }
    }
    reqCopy.Extra.recentBlockhash = latestBlockhash.Value.Blockhash;
    reqCopy.Extra.lastValidBlockHeight = latestBlockhash.Value.LastValidBlockHeight;
  }

  return reqCopy;
}

function nilCheck(v) {
  return v === null ? null : Symbol("non-null");
}

/**
 * Models `UptoSvmScheme.EnhancePaymentRequirements` (`go/mechanisms/svm/upto/server/scheme.go`)
 * with a fixed valid test `receiverAuthorizer`.
 */
async function enhanceUptoServer(rpc, variant, rpcUrl, requirements, supportedKind) {
  // upto/server/scheme.go L306-312 already allocates a fresh merged map
  const extra = { ...requirements.Extra, ...supportedKind.Extra };
  extra.receiverAuthorizer = AUTHORIZER;

  if (rpcUrl) {
    const { out: latest, err } = await solanaGoGetLatestBlockhash(rpc, rpcUrl);
    if (variant === "base_3b0b1d77") {
      // Base L361: checked `err != nil || latest == nil`, missing `latest.Value == nil` and deletes!
      if (err !== null || latest === null) {
        return { ...requirements, Extra: extra };
      }
      if (latest.Value === null) throw new NilPointerPanic("latest.Value.Blockhash");
    } else {
      // PR #5002 L361-366: guard latest.Value == nil and drop all 3 coupled hints
      if (err !== null || latest === null || latest.Value === null) {
        delete extra.recentBlockhash;
        delete extra.lastValidBlockHeight;
        delete extra.recentSlot;
        return { ...requirements, Extra: extra };
      }
    }
    extra.recentBlockhash = latest.Value.Blockhash;
    extra.lastValidBlockHeight = latest.Value.LastValidBlockHeight;
    extra.recentSlot = latest.Context.Slot;
  }

  return { ...requirements, Extra: extra };
}

/**
 * Models Go buyer hint resolution (`exact/client/scheme.go` L255-272 & `svm/utils.go` L481-505)
 * for the fixed valid test base58 blockhashes and decimal slot strings in this demo.
 */
async function buildBuyerQuoteOutcome(rpc, scheme, buyerRpcUrl, wireQuote) {
  let txHash = wireQuote.Extra.recentBlockhash;
  if (typeof txHash !== "string" || ![STALE_HASH, FRESH_HASH].includes(txHash)) {
    const { out } = await solanaGoGetLatestBlockhash(rpc, buyerRpcUrl);
    txHash = out.Value.Blockhash;
  }

  if (scheme === "exact") {
    return { txHash };
  }

  let openSlot = wireQuote.Extra.recentSlot;
  if (openSlot === undefined || !/^\d+$/.test(String(openSlot))) {
    const slotReply = await rpc.post(buyerRpcUrl, "getSlot");
    openSlot = String(slotReply.result);
  } else {
    openSlot = String(openSlot);
  }
  return { txHash, openSlot };
}

async function runCase(rpc, scheme, mode, variant, { slotOnly = false } = {}) {
  rpc.resetCalls();
  rpc.setSellerMode(mode);

  const input = {
    Scheme: scheme,
    Extra: slotOnly
      ? { memo: "order-42" }
      : { memo: "order-42", recentBlockhash: STALE_HASH, lastValidBlockHeight: "12345" },
  };
  const kind = {
    Scheme: scheme,
    Extra: scheme === "upto"
      ? { feePayer: FEE_PAYER, recentSlot: "12345" }
      : { feePayer: FEE_PAYER },
  };
  const savedInput = { ...input.Extra };
  const savedKind = { ...kind.Extra };

  try {
    const quote = scheme === "exact"
      ? await enhanceExactServer(rpc, variant, `${rpc.baseUrl}/seller`, input, kind)
      : await enhanceUptoServer(rpc, variant, `${rpc.baseUrl}/seller`, input, kind);

    if (variant === "pr_5002") {
      assert.deepEqual(input.Extra, savedInput, "caller input.Extra must not be mutated");
      assert.deepEqual(kind.Extra, savedKind, "facilitator kind.Extra must not be mutated");
      assert.equal(quote.Extra.memo, "order-42");
      assert.equal(quote.Extra.feePayer, FEE_PAYER);
    }

    const wireQuote = JSON.parse(JSON.stringify(quote));
    const buyer = await buildBuyerQuoteOutcome(rpc, scheme, `${rpc.baseUrl}/buyer`, wireQuote);
    return {
      panicked: false,
      hintsLeft: Object.keys(wireQuote.Extra).filter((k) =>
        ["recentBlockhash", "lastValidBlockHeight", "recentSlot"].includes(k)
      ),
      txHash: buyer.txHash,
      openSlot: buyer.openSlot ?? "-",
      calls: rpc.getCalls(),
    };
  } catch (err) {
    if (err instanceof NilPointerPanic) {
      return { panicked: true, panic: "PANIC (nil ptr deref)", txHash: "-", openSlot: "-", calls: rpc.getCalls() };
    }
    throw err;
  }
}

const shortHash = (h) => (h === "-" ? "-" : `${h.slice(0, 6)}… (${h === FRESH_HASH ? "FRESH" : "STALE"})`);

async function main() {
  const rpc = await startLocalJsonRpc();
  try {
    console.log("x402 PR #5002 · Go SVM Server Blockhash Hint Cleanup & Map Isolation Repro");
    console.log(`Transport    : ${rpc.transport}`);
    console.log("Upstream ref : x402-foundation/x402 commit 1cd74761 (parent 3b0b1d77, Go 1.26.10 / solana-go v1.23.0)");
    console.log("Note         : txHash below denotes the Solana transaction recentBlockhash lifetime field.\n");

    console.log("1) Degraded Seller getLatestBlockhash Matrix (prefilled stale hash 5Tx8F3… & slot 12345)");
    console.log("-".repeat(102));
    console.log(
      "Scheme | Seller RPC reply     | Base 3b0b1d77 outcome              | PR #5002 (1cd74761) outcome"
    );
    console.log("-".repeat(102));

    for (const scheme of ["exact", "upto"]) {
      for (const mode of ["rpc_error", "null_result", "null_value"]) {
        const base = await runCase(rpc, scheme, mode, "base_3b0b1d77");
        const fixed = await runCase(rpc, scheme, mode, "pr_5002");

        if (mode === "rpc_error") {
          assert.equal(base.panicked, false);
          assert.equal(base.txHash, STALE_HASH);
        } else if (mode === "null_result") {
          if (scheme === "exact") {
            assert.equal(base.panicked, true);
          } else {
            assert.equal(base.panicked, false);
            assert.equal(base.txHash, STALE_HASH);
            assert.equal(base.openSlot, "12345");
          }
        } else if (mode === "null_value") {
          assert.equal(base.panicked, true);
        }

        assert.equal(fixed.panicked, false);
        assert.deepEqual(fixed.hintsLeft, []);
        assert.equal(fixed.txHash, FRESH_HASH);
        if (scheme === "upto") assert.equal(fixed.openSlot, "98765");

        const baseText = base.panicked
          ? base.panic
          : scheme === "upto"
            ? `${shortHash(base.txHash)}, slot=${base.openSlot}`
            : shortHash(base.txHash);
        const fixText = scheme === "upto"
          ? `${shortHash(fixed.txHash)}, slot=${fixed.openSlot}`
          : shortHash(fixed.txHash);

        console.log(
          `${scheme.padEnd(6)} | ${mode.padEnd(20)} | ${baseText.padEnd(34)} | ${fixText}`
        );
      }
    }

    console.log("\n2) Partial-Hint Trap in `upto` (only facilitator recentSlot='12345' prefilled, seller RPC fails)");
    console.log("-".repeat(102));
    const slotBase = await runCase(rpc, "upto", "rpc_error", "base_3b0b1d77", { slotOnly: true });
    const slotFix = await runCase(rpc, "upto", "rpc_error", "pr_5002", { slotOnly: true });
    assert.equal(slotBase.txHash, FRESH_HASH);
    assert.equal(slotBase.openSlot, "12345");
    assert.equal(slotFix.txHash, FRESH_HASH);
    assert.equal(slotFix.openSlot, "98765");
    console.log(
      `Base 3b0b1d77 : txHash=${shortHash(slotBase.txHash)}, openSlot=${slotBase.openSlot} (STALE! RPC calls: ${slotBase.calls.join(", ")})`
    );
    console.log(
      `PR #5002      : txHash=${shortHash(slotFix.txHash)}, openSlot=${slotFix.openSlot} (FRESH! RPC calls: ${slotFix.calls.join(", ")})`
    );

    console.log("\n3) Direct `exact` Call Shared `map[string]any` Trap (Call 1 RPC ok -> Call 2 RPC error)");
    console.log("-".repeat(102));
    for (const [variant, label] of [
      ["base_3b0b1d77", "base_3b0b1d77"],
      ["naive_delete_no_clone", "delete_no_clone (sim)"],
      ["pr_5002", "pr_5002 (maps.Clone)"],
    ]) {
      const callerInput = { Scheme: "exact", Extra: { memo: "abc" } };
      const savedInput = { ...callerInput.Extra };
      const kind = { Scheme: "exact", Extra: { feePayer: FEE_PAYER } };

      rpc.setSellerMode("success_call1");
      const firstQuote = await enhanceExactServer(rpc, variant, `${rpc.baseUrl}/seller`, callerInput, kind);
      const firstSnapshot = { ...firstQuote.Extra };
      const firstChangedInput = JSON.stringify(callerInput.Extra) !== JSON.stringify(savedInput);

      rpc.setSellerMode("rpc_error");
      const secondQuote = await enhanceExactServer(rpc, variant, `${rpc.baseUrl}/seller`, firstQuote, kind);
      const firstOutputUnchanged = JSON.stringify(firstQuote.Extra) === JSON.stringify(firstSnapshot);

      if (variant === "base_3b0b1d77") {
        assert.equal(firstChangedInput, true);
        assert.equal(secondQuote.Extra.recentBlockhash, STALE_HASH);
      } else if (variant === "naive_delete_no_clone") {
        assert.equal(firstChangedInput, true);
        assert.equal(firstOutputUnchanged, false);
        assert.equal(firstQuote.Extra.memo, "abc");
        assert.equal(firstQuote.Extra.feePayer, FEE_PAYER);
        assert.equal(firstQuote.Extra.recentBlockhash, undefined);
      } else {
        assert.equal(firstChangedInput, false);
        assert.equal(firstOutputUnchanged, true);
        assert.equal(secondQuote.Extra.recentBlockhash, undefined);
      }

      console.log(
        `${label.padEnd(22)} | callerMutated=${String(firstChangedInput).padEnd(5)} | call1QuoteIntact=${String(firstOutputUnchanged).padEnd(5)} | call2Hash=${secondQuote.Extra.recentBlockhash ? shortHash(secondQuote.Extra.recentBlockhash) : "<omitted>"}`
      );
    }

    console.log("\nAll assertions passed (exit 0).");
  } finally {
    await rpc.close();
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
