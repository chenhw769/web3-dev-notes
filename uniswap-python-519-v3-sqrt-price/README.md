# One raw unit below parity in Uniswap V3

With `a = 10**18` and `b = a - 1`, the target ratio is just below one.
The baseline in [uniswap-python PR #519](https://github.com/uniswap-python/uniswap-python/pull/519) still returns exactly `2**96`.
That puts a freshly initialized pool at tick **0**. The integer result puts it at **−1**.

## Try it offline

Run [repro.py](./repro.py) in this directory with a standard binary64 build of Python 3.12. No packages, wallet or RPC are required.

```sh
python3 repro.py
```

The script runs the arithmetic of both commits. It prints the integer gap before conversion, the float in hexadecimal, each encoding and its bounds check. The **ticks** below come from a separate local Anvil run.

| Raw token1 amount | Baseline `738d33f` | Patch `5457003` | Patch minus 2⁹⁶ | Initial tick, old → new |
| --- | ---: | ---: | ---: | ---: |
| `a - 1` | 79228162514264337593543950336 | 79228162514264337553929869078 | −39,614,081,258 | 0 → −1 |
| `a` | 79228162514264337593543950336 | 79228162514264337593543950336 | 0 | 0 → 0 |
| `a + 1` | 79228162514264337593543950336 | 79228162514264337633158031593 | +39,614,081,257 | 0 → 0 |

## Where the unit disappears

Here `a = amount_0` and `b = amount_1` are raw token0 and token1 amounts. For integers `a > 0` and `b >= 0` the encoder targets `floor(2**96 * sqrt(b / a))`. The ratio is in base units, before any adjustment for token decimals.

[Both versions](https://github.com/uniswap-python/uniswap-python/blob/738d33fa70727e7afb6dde650c06f47f8c16896f/uniswap/util.py#L122-L126) compute the same **integer** `ratioX192 = (b << 192) // a`. Only the return line [changes](https://github.com/uniswap-python/uniswap-python/blob/5457003fb49588702b2af1d5dd1eaf6df7e6dd22/uniswap/util.py#L122-L126).

```diff
-    return int(math.sqrt(ratioX192))
+    return math.isqrt(ratioX192)
```

For `b = a - 1`, the quotient is below 2¹⁹². When `math.sqrt` converts it to [binary64](https://docs.python.org/3.12/tutorial/floatingpoint.html), the 53-bit significand rounds it up to 2¹⁹² (`0x1.0000000000000p+192`). The square root is now 2⁹⁶. The final `int` cannot recover the lost difference. Just below 2⁹⁶, adjacent binary64 numbers are 2⁴³ apart.

Moving 2⁹⁶ inside the root squares the scale to 2¹⁹². Why can we discard the remainder? If `k = floor(sqrt(x))` for `x >= 0`, then `k² ≤ x < (k+1)²`. Both endpoints are integers, so `floor(x)` stays in the same interval. [math.isqrt](https://docs.python.org/3.12/library/math.html#math.isqrt) returns that exact integer root rounded down.

## Test the encoding directly

The last row gives two distinct encodings in the same tick. For a nonnegative integer candidate `q`, check **both** bounds without a second square root.

```python
assert q**2 * a <= (b << 192) < (q + 1)**2 * a
```

To run the [six upstream cases](https://github.com/uniswap-python/uniswap-python/blob/5457003fb49588702b2af1d5dd1eaf6df7e6dd22/tests/units/test_encode_sqrt_ratio.py#L8-L15), use the **uniswap-python repository root**, checked out at `5457003fb49588702b2af1d5dd1eaf6df7e6dd22` with its test dependencies installed.

```sh
python -m pytest -q tests/units/test_encode_sqrt_ratio.py
python -m pytest -q tests/units
```

On CPython 3.12.14 the patch passed 6/6 cases and 279/279 unit tests. Copying just that new test file to a separate baseline checkout gave 1/6. The [sync](https://github.com/uniswap-python/uniswap-python/blob/5457003fb49588702b2af1d5dd1eaf6df7e6dd22/uniswap/uniswap.py#L1416-L1422) and [async](https://github.com/uniswap-python/uniswap-python/blob/5457003fb49588702b2af1d5dd1eaf6df7e6dd22/uniswap/asyncuniswap.py#L1444-L1450) initialization branches both pass the encoder result to the pool.

## What was verified

- On 2026-12-31, [PR #519](https://github.com/uniswap-python/uniswap-python/pull/519) was open and unmerged, with a [Greptile comment](https://github.com/uniswap-python/uniswap-python/pull/519#issuecomment-7907969155), the author's [Anvil follow-up](https://github.com/uniswap-python/uniswap-python/pull/519#issuecomment-7983295458) and no formal approval. The [two-file diff](https://github.com/uniswap-python/uniswap-python/pull/519/files) changes the encoder and adds regression tests.
- Both [base](https://github.com/uniswap-python/uniswap-python/blob/738d33fa70727e7afb6dde650c06f47f8c16896f/pyproject.toml#L1-L4) and [head](https://github.com/uniswap-python/uniswap-python/blob/5457003fb49588702b2af1d5dd1eaf6df7e6dd22/pyproject.toml#L1-L4) say `0.9.0`. The [release workflow](https://github.com/uniswap-python/uniswap-python/blob/5457003fb49588702b2af1d5dd1eaf6df7e6dd22/.github/workflows/release.yml#L26-L30) sets the version from the tag. These files do not establish PyPI availability.
- Local Anvil, `@uniswap/v3-core@1.0.1`, fee tier 3000. All six [initialize](https://github.com/Uniswap/v3-core/blob/ed88be38ab2032d82bf10ac6f8d03aa631889d48/contracts/UniswapV3Pool.sol#L271-L289) calls used the same pool, restoring its pre-init state after each run. Each `Initialize` event matched `slot0()` for price encoding and tick. No full mint path, swaps, mainnet or agent integration were exercised.
- For `S(t) = getSqrtRatioAtTick(t)`, [TickMath](https://github.com/Uniswap/v3-core/blob/ed88be38ab2032d82bf10ac6f8d03aa631889d48/contracts/libraries/TickMath.sol#L13-L63) maps `[S(-1), 2**96)` to tick −1 and `[2**96, S(1))` to tick 0 at initialization. The pool requires a `uint160` in `[MIN_SQRT_RATIO, MAX_SQRT_RATIO)`. The arithmetic helper does not enforce this range.
