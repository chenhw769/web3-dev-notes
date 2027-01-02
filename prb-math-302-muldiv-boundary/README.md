# Without a 512-bit `DIV` opcode, what makes `mulDiv` round down across a whole-number boundary?

A self-contained Python + Foundry reproduction anchored in [PaulRBerg/prb-math#302](https://github.com/PaulRBerg/prb-math/pull/302) (**Merged** on `2026-12-23`, fuzz-test-only contribution, `Refs #20`).

## Counterintuitive Contrast Upfront

Suppose we call PRBMath's unsigned [`Common.mulDiv(x, y, d)`](https://github.com/PaulRBerg/prb-math/blob/e5b368fcc252c4020a36e0af744af55deb679aa4/src/Common.sol#L437-L519) with:

- `y = 2^128` (`340282366920938463463374607431768211456`)
- `d = 2 * (y + 1) = 2^129 + 2` (`680564733841876926926749214863536422914`)
- `x` stepping across `d - 1`, `d`, and `d + 1`

Every intermediate product `x * y` exceeds `2^257`, so a single 256-bit division cannot divide the full product (`prod1 = 2 != 0`). Because `0 < y / d < 1`, the exact mathematical quotients are `y - y/d`, `y`, and `y + y/d`, straddling the integer `y`:

| Input `x` | 512-bit `[prod1, prod0]` | `rem = mulmod(x, y, d)` | Limb borrow `rem > prod0` | Skip `- rem`, multiply by `inv` | Wide-path round-up mutant | `Common.mulDiv(x, y, d)` |
| :--- | :--- | :--- | :---: | :--- | :--- | :--- |
| `d - 1` | `(2, y)` | `y + 2` | **`1`** | `2^255 + y/2` *(incorrect 256-bit result)* | **`y`** *(off by +1)* | **`y - 1`** |
| `d` | `(2, 2y)` | `0` | `0` | `y` | `y` | **`y`** |
| `d + 1` | `(2, 3y)` | `y` | `0` | `2^255 + 3y/2` *(incorrect 256-bit result)* | **`y + 1`** *(off by +1)* | **`y`** |

Two surprises jump out immediately:

1. **Modular inverse multiplication alone does not guarantee floor division.** Subtracting `remainder = mulmod(x, y, d)` first turns the 512-bit dividend into an exact multiple `q * d` and guarantees the intended floor quotient across all valid inputs. For the two non-exact inputs above, skipping remainder subtraction produces 256-bit values on the order of `2^255`.
2. **All 9 pre-`#302` direct `Common_MulDiv_` tests still passed when the 512-bit path rounded up.** Before PR `#302`, the direct `Common_MulDiv_` unit and fuzz files tested seven zero-denominator reverts, one `uint256` overflow revert, two 256-bit products, and a single returning 512-bit product `mulDiv(MAX, MAX, MAX)` whose remainder is `0`. None checked a successful wide-path division with a non-zero remainder (`prod1 != 0 && remainder != 0`).

## Quick Run

Zero-dependency Python 3 trace (standard library only, `< 0.1s`):

```bash
python3 repro.py
```

Offline Foundry verification against verbatim upstream [`src/Common.sol`](src/Common.sol) at merge commit [`e5b368fc`](https://github.com/PaulRBerg/prb-math/blob/e5b368fcc252c4020a36e0af744af55deb679aa4/src/Common.sol#L437-L519) (requires local `forge` + `solc 0.8.30`; zero external git submodules needed):

```bash
forge test --offline
FOUNDRY_PROFILE=ci forge test --offline
```

## Why It Happens

1. **512-bit reconstruction (`Common.sol` [L441–447](https://github.com/PaulRBerg/prb-math/blob/e5b368fcc252c4020a36e0af744af55deb679aa4/src/Common.sol#L441-L447)):** `mulDiv` computes `prod0 = mul(x, y)` (`mod 2^256`) and Yul `mm = mulmod(x, y, not(0))` (`mod 2^256 - 1`), reconstructing `x * y = prod1 * 2^256 + prod0`. When `prod1 == 0 || denominator == 0` ([L450–454](https://github.com/PaulRBerg/prb-math/blob/e5b368fcc252c4020a36e0af744af55deb679aa4/src/Common.sol#L450-L454)), it falls back to `prod0 / denominator`; after `denominator == 0` is ruled out, `prod1 >= denominator` ([L457–459](https://github.com/PaulRBerg/prb-math/blob/e5b368fcc252c4020a36e0af744af55deb679aa4/src/Common.sol#L457-L459)) means the quotient cannot fit in `uint256` and reverts with `PRBMath_MulDiv_Overflow`.
2. **Remainder subtraction sets the rounding direction; borrow preserves 512-bit subtraction ([L466–474](https://github.com/PaulRBerg/prb-math/blob/e5b368fcc252c4020a36e0af744af55deb679aa4/src/Common.sol#L466-L474)):**
   ```solidity
   remainder := mulmod(x, y, denominator)
   prod1 := sub(prod1, gt(remainder, prod0))
   prod0 := sub(prod0, remainder)
   ```
   Subtracting `remainder = (x * y) mod d` turns `x * y` into `q * d`, which is what rounds `x * y / d` toward zero (`floor`). Whenever `remainder > prod0`—as in `x = d - 1` above, where `prod0 = y < remainder = y + 2`—`gt(remainder, prod0)` borrows `1` from `prod1`, turning `(2, y)` into `(1, 2^256 - 2) = d * (y - 1)`. (Borrow is specifically for cross-limb `2^256` underflow, not a universal prerequisite for rounding down: for `y = 2^128 + 1, d = 2^128 + 2`, `x = d - 1` has `remainder = 1 <= prod0`, `borrow = 0`, and still floors to `y - 1`.)
3. **Power-of-two factoring + Hensel modular inverse ([L480–517](https://github.com/PaulRBerg/prb-math/blob/e5b368fcc252c4020a36e0af744af55deb679aa4/src/Common.sol#L480-L517)):** Factoring out `lpotdod = d & (~d + 1)` leaves an odd divisor `odd_d`, which has a unique multiplicative inverse modulo `2^256`. Starting from the 4-bit seed `(3 * odd_d) ^ 2` (where `^` is bitwise XOR), six Newton–Raphson (`Hensel`) iterations lift precision to 256 bits (`4 -> 8 -> 16 -> 32 -> 64 -> 128 -> 256`), and `prod0 * inverse` modulo `2^256` recovers `q < 2^256`.
4. **Testing 512-bit rounding without a 512-bit test oracle ([`test/fuzz/common/mulDiv.t.sol` L16–25](https://github.com/PaulRBerg/prb-math/blob/e5b368fcc252c4020a36e0af744af55deb679aa4/test/fuzz/common/mulDiv.t.sol#L16-L25)):** Bounding `denominator` to `[2^128 + 1, type(uint256).max - 1]` and `y` to `[2^128, denominator - 1]` guarantees `x * y >= 2^256` (`prod1 >= 1`) on all three straddle calls while keeping `0 < y / denominator < 1`, so the expected floors are known closed-form `uint256` values: `y - 1`, `y`, and `y`.

## Scope Boundaries & Provenance

- **Upstream PR:** [PaulRBerg/prb-math#302](https://github.com/PaulRBerg/prb-math/pull/302), **Merged** on `2026-12-23` into `main` at commit [`e5b368fcc252c4020a36e0af744af55deb679aa4`](https://github.com/PaulRBerg/prb-math/commit/e5b368fcc252c4020a36e0af744af55deb679aa4) (PR head [`424a8d2da2df5299f42813c219a947a60388ee6c`](https://github.com/PaulRBerg/prb-math/commit/424a8d2da2df5299f42813c219a947a60388ee6c), base [`75fa41767823deb1076d8fca18644e357c2d0193`](https://github.com/PaulRBerg/prb-math/commit/75fa41767823deb1076d8fca18644e357c2d0193), `@prb/math` `4.2.5`, `Refs #20`).
- **Actual contribution:** Test-only (`+11 / -0` in [`test/fuzz/common/mulDiv.t.sol`](https://github.com/PaulRBerg/prb-math/blob/e5b368fcc252c4020a36e0af744af55deb679aa4/test/fuzz/common/mulDiv.t.sol#L16-L25)). PR `#302` did **not** modify `src/Common.sol`, fix an upstream library bug, or edit documentation.
- **Verified locally vs. PR record:** Verified locally with Python `3.14.7`, Foundry `forge` `1.9.0`, and `solc 0.8.30+commit.73712a01` (both default `256` fuzz runs and `ci` `10,000` fuzz runs against verbatim [`src/Common.sol`](src/Common.sol); MIT license included in [`PRBMath-LICENSE.md`](PRBMath-LICENSE.md)). The full 457-test upstream repository run (`just full-check` / `just build`) is cited from the PR `#302` merge record and was not re-executed here.
- **Non-extrapolation boundaries:** This property checks unsigned `Common.mulDiv` floor behavior only along the whole-number boundary `y ± y/d` (`prod1 > 0`, `denominator > 2^128`, `result < 2^256`). It does not test `mulDiv18`, `mulDivSigned`, or complete equivalence across all `(x, y, denominator)` triples; tracking issue [#20](https://github.com/PaulRBerg/prb-math/issues/20) remains open upstream.
