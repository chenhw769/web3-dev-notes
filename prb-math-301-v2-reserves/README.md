# Why a V2 reserve ratio of 3,000 can look like 0.000000003

A local Foundry example for [PRBMath #301](https://github.com/PaulRBerg/prb-math/pull/301). We are measuring **whole units of token1 per whole token0 in the reserves**, before any trade.

## Run it

Use a POSIX shell with Git, tar and Foundry. Run these commands from this directory. The first setup fetches two pinned source trees from GitHub. Forge may also download the selected compiler. The tests run locally without an RPC endpoint, private key or live pool.

```sh
sh setup.sh
forge test --use 0.8.19 --evm-version paris --match-contract '^ReserveTest$' --fuzz-runs 10000
forge test --use 0.8.30 --evm-version shanghai --match-contract '^ReserveTest$' --fuzz-runs 10000 --force
```

Expect **10 passing tests per compiler**, including 10,000 cases of `testFuzzRatio` in each run. The seed is `0x83`. With local compilers, pass their paths to `--use` and add `--offline` after setup.

For a short trace of the forward case, run the following command. The trace shows the mock calls. The [assertions in testForward](test/Reserves.t.sol) check the three results.

```sh
forge test --use 0.8.30 --evm-version shanghai --match-test testForward -vvvv
```

## Same inputs, three calculations

The [V2 pair interface](https://github.com/Uniswap/v2-core/blob/6a9e7c97860676e0992f22a49665760444c1cdf5/contracts/interfaces/IUniswapV2Pair.sol#L38-L40) returns two raw reserves and a timestamp from `getReserves()`. Supply the decimals separately, in `token0`, `token1` order.

| Token | Whole tokens | Decimals | Smallest units per token | Raw reserve |
| --- | ---: | ---: | ---: | ---: |
| token0 | 2 | 18 | `1e18` | `2e18` |
| token1 | 6,000 | 6 | `1e6` | `6000e6` |

The expected ratio is 6,000 ÷ 2 = 3,000. Here, `reserve0` and `reserve1` are `uint112` variables.

| Expression | Result as an integer or wrapped value | Value read on its scale |
| --- | ---: | ---: |
| `reserve1 / reserve0` | `0` | 0 |
| `ud(reserve1).div(ud(reserve0))` | `ud(3e9)` | 0.000000003 |
| `token1PerToken0(pair, 18, 6)` | `ud(3000e18)` | 3,000 |

[Solidity integer division](https://docs.soliditylang.org/en/v0.8.30/types.html#division) truncates toward zero. Expressions made entirely of numeric literals follow [different rules](https://docs.soliditylang.org/en/v0.8.30/types.html#rational-and-integer-literals).

[ud(x)](https://github.com/PaulRBerg/prb-math/blob/75fa41767823deb1076d8fca18644e357c2d0193/src/ud60x18/Casting.sol#L101-L104) wraps the same integer. [UD60x18 uses 1e18 for one](https://github.com/PaulRBerg/prb-math/blob/75fa41767823deb1076d8fca18644e357c2d0193/src/ud60x18/Constants.sol#L42-L44). Read on that scale, `6000e6` means 0.000000006. Divide by 2 and the result is a trillion times too small. This call succeeds.

### Normalize first, then wrap

[The helper](src/Reserves.sol) checks the inputs, widens each reserve to `uint256`, then multiplies it by `10 ** (18 - d)` for its own decimal count `d`. The factors here are 1 and `1e12`. A large reserve with few decimals can overflow a 112-bit product. This example’s `6000e6 × 1e12` fits in 112 bits.

```solidity
    UD60x18 amount0 = ud(uint256(reserve0) * 10 ** (18 - decimals0));
    UD60x18 amount1 = ud(uint256(reserve1) * 10 ** (18 - decimals1));
    return amount1.div(amount0);
```

[div](https://github.com/PaulRBerg/prb-math/blob/75fa41767823deb1076d8fca18644e357c2d0193/src/ud60x18/Math.sol#L85-L101) calls [Common.mulDiv](https://github.com/PaulRBerg/prb-math/blob/75fa41767823deb1076d8fca18644e357c2d0193/src/Common.sol#L421-L459) with the unwrapped numerator, `1e18` and the unwrapped denominator. Here `mulDiv(6000e18, 1e18, 2e18)` yields the integer `3000e18`. The wrapped quotient therefore represents **3,000**. Unsigned results round down to a multiple of 10⁻¹⁸.

### Three useful tests

- **Same decimals.** With raw reserves `(3, 1)` and decimals `(6, 6)`, both wrapped amounts are a trillion times too small if you skip normalization. The common factor cancels in this direct ratio. Both routes give `ud(333_333_333_333_333_333)`. Checking only the quotient misses the incorrect amounts.
- **Reverse order.** Set the mock to `(6000e6, 2e18)` with decimals `(6, 18)`. Raw integer division gives `333333333`. Integer division **after scaling** gives `0`. Normalized fixed-point division returns `ud(333_333_333_333_333)`, which represents 0.000333333333333333, the rounded-down value of 1/3000.
- **Below one tick.** Even with nonzero reserves, a positive ratio smaller than 10⁻¹⁸ gives `ud(0)`. See `testBelowOneUnit`.

## Boundaries and provenance

This helper requires nonzero reserves and 0–18 decimals. It reverts with `UnsupportedDecimals` or `EmptyReserves`. It cannot verify the caller’s decimal counts. The [spot reserve ratio](https://developers.uniswap.org/docs/protocols/v2/concepts/pricing) excludes fees and price impact. Reserves can change within a transaction. Do not use this value alone as a swap quote or a price oracle. This example uses only a local V2-style mock.

[PR #301](https://github.com/PaulRBerg/prb-math/pull/301) merged into `main` on 2026-12-22 after [discussion in #83](https://github.com/PaulRBerg/prb-math/issues/83#issuecomment-7915010634). It added a [README example](https://github.com/PaulRBerg/prb-math/blob/75fa41767823deb1076d8fca18644e357c2d0193/README.md#L81-L116) only. [src/Reserves.sol](src/Reserves.sol) matches [lines 90–112](https://github.com/PaulRBerg/prb-math/blob/75fa41767823deb1076d8fca18644e357c2d0193/README.md#L90-L112) byte for byte. The [package version at merge](https://github.com/PaulRBerg/prb-math/blob/75fa41767823deb1076d8fca18644e357c2d0193/package.json#L4) was 4.2.5. The earlier [v4.2.5 README](https://github.com/PaulRBerg/prb-math/blob/v4.2.5/README.md) lacks the example.

- [setup.sh](setup.sh) pins PRBMath at `75fa417` and [forge-std v1.16.2](https://github.com/foundry-rs/forge-std/tree/bf647bd6046f2f7da30d0c2bf435e5c76a780c1b). See [foundry.toml](foundry.toml) for remappings and the fuzz seed. [Upstream license](PRBMath-LICENSE.md).
- Verified locally with Forge 1.9.0 and the two compiler targets above. This standalone suite adds comparison assertions to the forward, reverse and same-decimal tests. The PR did not add library code or repository tests.
- Separately, all eight [upstream division tests](https://github.com/PaulRBerg/prb-math/blob/75fa41767823deb1076d8fca18644e357c2d0193/test/unit/ud60x18/math/div/div.t.sol) passed on Solidity 0.8.30. The PR description reports 456 passing tests in each of the author’s local default and CI profiles. The full suite was not rerun for this example.
