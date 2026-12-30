// A model of one mcpc session. Real files and processes, simulated payments.
// Run with "node demo.mjs". No packages, RPC, wallet or signing required.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { writeSync, mkdtempSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const price = 600_000n;
const unit = 1_000_000n;
const format = n => (Number(n) / Number(unit)).toFixed(2); // display these small values only
const load = path => JSON.parse(readFileSync(path, 'utf8'));
function save(path, value) {
  writeFileSync(path + '.tmp', JSON.stringify(value), { mode: 0o600 });
  renameSync(path + '.tmp', path);
}

// A new child process reads just the session fields for every payment attempt.
function attempt(path, message) {
  const session = load(path);
  const total = BigInt(session.x402AuthorizedAtomic ?? '0');
  const left = BigInt(session.x402BudgetUsd) * unit - total;
  if (price > left) {
    console.log(`echo message:=${message} | payment refused | $${format(left)} left | exit 1`);
    process.exitCode = 1;
    return;
  }
  const authorization = { value: price.toString() }; // stand-in for a signed payment
  session.x402AuthorizedAtomic = (total + price).toString();
  save(path, session);
  console.log(`saved x402AuthorizedAtomic = "${session.x402AuthorizedAtomic}"`);
  writeSync(3, JSON.stringify({ authorization, echo: message })); // deliver only after the write
}

function run() {
  const dir = mkdtempSync(join(tmpdir(), 'mcpc-budget-'));
  const path = join(dir, 'sessions.json');
  try {
    save(path, { x402BudgetUsd: 1 });
    let payer = 2n * unit, recipient = 0n;
    const balances = () => `payer ${format(payer)} | recipient ${format(recipient)} USDC`;
    console.log('Model | session cap $1.00 | ' + balances());
    function call(message, expectedStatus) {
      const child = spawnSync(process.execPath, [process.argv[1], 'call', path, message],
        { encoding: 'utf8', stdio: ['ignore', 'pipe', 'inherit', 'pipe'] });
      if (child.error) throw child.error;
      assert.equal(child.status, expectedStatus);
      process.stdout.write(child.stdout);
      const payload = child.output[3];
      return payload ? JSON.parse(payload) : null;
    }

    const first = call('paid', 0);
    assert.deepEqual(first, { authorization: { value: '600000' }, echo: 'paid' });
    assert.equal(load(path).x402AuthorizedAtomic, '600000');
    console.log(`echo message:=paid | echo: ${first.echo} | still unsettled`);
    console.log('New process, same session | ' + balances());
    const second = call('again', 1);
    assert.equal(second, null);
    assert.equal(load(path).x402AuthorizedAtomic, '600000');

    const value = BigInt(first.authorization.value);
    payer -= value;
    recipient += value;
    assert.equal(payer, 1_400_000n);
    assert.equal(recipient, 600_000n);
    console.log('Simulated settlement | ' + balances());
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

if (process.argv[2] === 'call') attempt(process.argv[3], process.argv[4]);
else run();
