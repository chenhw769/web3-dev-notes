#!/usr/bin/env python3
"""Zero-dependency reproduction for PaulRBerg/prb-math#302 (merge commit e5b368fc).

Traces PRBMath's 512-by-256 `Common.mulDiv(x, y, denominator)` word-for-word in
256-bit EVM arithmetic across an integer boundary `y`, demonstrates how subtracting
`remainder = mulmod(x, y, d)` guarantees exact floor division across all valid wide
inputs, and reproduces the disposable wide-path round-up mutant experiment from PR #302
(8 pre-#302 unit-test cases + 1 representative zero-denominator fuzz input pass, while
`testFuzz_MulDiv_RoundsDownWithWideProduct` catches the mutant on assertion #1).
"""

from __future__ import annotations

import random
from dataclasses import dataclass

M = 1 << 256
MASK = M - 1
MAX_UINT256 = MASK


class DivisionByZeroPanic(Exception):
    """Solidity Panic(0x12)."""


class MulDivOverflow(Exception):
    """PRBMath_MulDiv_Overflow(x, y, denominator)."""


@dataclass(frozen=True)
class WideTrace:
    x: int
    y: int
    d: int
    prod1: int
    prod0: int
    remainder: int
    borrow: int
    exact_prod1: int
    exact_prod0: int
    lpotdod: int
    odd_d: int
    shifted_prod0: int
    inverse: int
    result: int
    unsubtracted_mod_mul: int


def trace_muldiv(x: int, y: int, denominator: int) -> tuple[int, WideTrace | None]:
    """Exact 256-bit EVM simulation of `src/Common.sol:mulDiv` (L437-519 @ e5b368fc)."""
    assert 0 <= x <= MASK and 0 <= y <= MASK and 0 <= denominator <= MASK

    # L443-447: 512-bit multiply [prod1 prod0] = x * y via Chinese Remainder Theorem
    mm = (x * y) % MASK if MASK else 0  # Yul mulmod(x, y, not(0))
    prod0 = (x * y) & MASK
    lt_mm_prod0 = 1 if mm < prod0 else 0
    prod1 = (mm - prod0 - lt_mm_prod0) & MASK
    assert (prod1 << 256) + prod0 == x * y

    # L450-454: 256-by-256 fast path & division-by-zero panic preservation
    if prod1 == 0 or denominator == 0:
        if denominator == 0:
            raise DivisionByZeroPanic("Panic(0x12): division by zero")
        return prod0 // denominator, None

    # L457-459: uint256 result overflow check
    if prod1 >= denominator:
        raise MulDivOverflow(f"PRBMath_MulDiv_Overflow({x}, {y}, {denominator})")

    # L466-474: subtract remainder = mulmod(x, y, denominator) from [prod1 prod0]
    remainder = (x * y) % denominator
    borrow = 1 if remainder > prod0 else 0
    exact_prod1 = (prod1 - borrow) & MASK
    exact_prod0 = (prod0 - remainder) & MASK
    assert ((exact_prod1 << 256) + exact_prod0) == (x * y) - remainder
    assert ((exact_prod1 << 256) + exact_prod0) % denominator == 0

    # L480-497: factor out largest power-of-two divisor `lpotdod`
    lpotdod = denominator & ((~denominator + 1) & MASK)
    odd_d = denominator // lpotdod
    flipped_lpotdod = ((((-lpotdod) & MASK) // lpotdod) + 1) & MASK
    shifted_prod0 = ((exact_prod0 // lpotdod) | ((exact_prod1 * flipped_lpotdod) & MASK)) & MASK

    # Counterfactual: what happens if we shift [prod1 prod0] WITHOUT subtracting remainder first?
    raw_shifted_prod0 = (((prod0 // lpotdod) | ((prod1 * flipped_lpotdod) & MASK))) & MASK

    # L502-511: 6 Newton-Raphson / Hensel lifting steps modulo 2^256 (4 -> 8 -> 16 -> 32 -> 64 -> 128 -> 256 bits)
    inverse = ((3 * odd_d) ^ 2) & MASK
    for _ in range(6):
        inverse = (inverse * ((2 - (odd_d * inverse & MASK)) & MASK)) & MASK
    assert (odd_d * inverse) & MASK == 1

    # L517: exact division via modular inverse modulo 2^256
    result = (shifted_prod0 * inverse) & MASK
    unsubtracted_mod_mul = (raw_shifted_prod0 * inverse) & MASK

    return result, WideTrace(
        x=x,
        y=y,
        d=denominator,
        prod1=prod1,
        prod0=prod0,
        remainder=remainder,
        borrow=borrow,
        exact_prod1=exact_prod1,
        exact_prod0=exact_prod0,
        lpotdod=lpotdod,
        odd_d=odd_d,
        shifted_prod0=shifted_prod0,
        inverse=inverse,
        result=result,
        unsubtracted_mod_mul=unsubtracted_mod_mul,
    )


def muldiv(x: int, y: int, denominator: int) -> int:
    res, _ = trace_muldiv(x, y, denominator)
    return res


def muldiv_wide_round_up_mutant(x: int, y: int, denominator: int) -> int:
    """Disposable mutant from PR #302: rounds UP non-exact results on the 512-bit wide path."""
    res, trace = trace_muldiv(x, y, denominator)
    if trace is None or trace.remainder == 0:
        return res
    if res == MAX_UINT256:
        raise MulDivOverflow(f"PRBMath_MulDiv_Overflow({x}, {y}, {denominator})")
    return res + 1


def verify_pre302_direct_tests(fn) -> None:
    """Reproduces the 8 pre-#302 unit-test cases + 1 representative zero-denominator fuzz input."""
    zero_denom_inputs = [
        (0, 0),
        (0, MAX_UINT256),
        (1, 1),
        (MAX_UINT256, 1),
        (1 << 128, 1 << 128),
        (MAX_UINT256, MAX_UINT256),
        ((1 << 192) + 7, (1 << 192) + 9),  # fuzz_RevertWhen_MulDiv_DenominatorZero sample
    ]
    for x, y in zero_denom_inputs:
        try:
            fn(x, y, 0)
        except DivisionByZeroPanic:
            pass
        else:
            raise AssertionError(f"Expected Panic(0x12) for ({x}, {y}, 0)")

    # test_MulDiv_NonzeroDenominator (3 assertions; only the 3rd enters prod1 != 0, and its remainder is 0!)
    assert fn(0, MAX_UINT256, 1) == 0
    assert fn(6, 7, 2) == 21
    assert fn(MAX_UINT256, MAX_UINT256, MAX_UINT256) == MAX_UINT256

    # test_RevertWhen_MulDiv_ResultOverflow
    try:
        fn(MAX_UINT256, MAX_UINT256, MAX_UINT256 - 1)
    except MulDivOverflow:
        pass
    else:
        raise AssertionError("Expected PRBMath_MulDiv_Overflow")


def fmt_y(val: int, y: int) -> str:
    if val == 0:
        return "0"
    if val == y - 1:
        return "y - 1"
    if val == y:
        return "y"
    if val == y + 1:
        return "y + 1"
    if val == y + 2:
        return "y + 2"
    if val == 2 * y:
        return "2y"
    if val == 3 * y:
        return "3y"
    if val == M - 2:
        return "2^256 - 2"
    if val == (1 << 255) + (y // 2):
        return "2^255 + y/2"
    if val == (1 << 255) + (3 * y // 2):
        return "2^255 + 3y/2"
    return f"0x{val:x}"[:18] + "..."


def main() -> None:
    y = 1 << 128
    d = 2 * (y + 1)  # 2^129 + 2 (even denominator > 2^128; 0 < y < d)

    print("=== PRBMath #302: 512-bit mulDiv Whole-Number Boundary Trace ===")
    print(f"y = 2^128          = {y}")
    print(f"d = 2*(2^128 + 1)  = {d}  (lpotdod = 2, odd factor = 2^128 + 1)")
    print()
    header = (
        f"{'x':<7} | {'[prod1, prod0]':<14} | {'rem':<7} | {'borrow':<6} | "
        f"{'exact [p1, p0]':<15} | {'no-rem * inv':<20} | {'roundUp mut':<11} | {'Common.mulDiv':<13}"
    )
    print(header)
    print("-" * len(header))

    labels = [("d - 1", d - 1, y - 1), ("d", d, y), ("d + 1", d + 1, y)]
    for label, x_val, expected in labels:
        actual, tr = trace_muldiv(x_val, y, d)
        assert tr is not None and actual == expected == (x_val * y) // d
        mutant_out = muldiv_wide_round_up_mutant(x_val, y, d)
        p_raw = f"({tr.prod1}, {fmt_y(tr.prod0, y)})"
        p_exact = f"({tr.exact_prod1}, {fmt_y(tr.exact_prod0, y)})"
        print(
            f"{label:<7} | {p_raw:<14} | {fmt_y(tr.remainder, y):<7} | {tr.borrow:<6} | "
            f"{p_exact:<15} | {fmt_y(tr.unsubtracted_mod_mul, y):<20} | "
            f"{fmt_y(mutant_out, y):<11} | {fmt_y(actual, y):<13}"
        )

    print()
    verify_pre302_direct_tests(muldiv)
    verify_pre302_direct_tests(muldiv_wide_round_up_mutant)
    print(
        "[PASS] Pre-#302 direct test scenarios reproduced (8 unit tests + 1 representative zero-denominator fuzz input): "
        "passes on Common.mulDiv AND passes on wide round-up mutant."
    )

    # Confirm PR #302 catches the wide-path round-up mutant on the very first assertion ("just below y")
    mutant_below = muldiv_wide_round_up_mutant(d - 1, y, d)
    assert mutant_below == y != y - 1
    print(f"[PASS] PR #302 straddle check catches wide round-up mutant on assertion #1: got y ({mutant_below}), expected y - 1.")

    # Deterministic fuzz sweep across 2,000 wide-product (d, y) pairs (covering borrow=1 and borrow=0, odd and even d)
    rng = random.Random(0x302)
    borrow_cases = 0
    no_borrow_cases = 0
    explicit_pairs = [
        (2 * (y + 1), y),                  # even d, borrow = 1 on d - 1
        ((1 << 128) + 2, (1 << 128) + 1),  # even d, borrow = 0 on d - 1 (remainder = 1 <= prod0)
        ((1 << 129) + 3, (1 << 128) + 5),  # odd d (lpotdod = 1)
        (MAX_UINT256 - 1, MAX_UINT256 - 2),  # near-uint256.max boundary
    ]
    for idx in range(2000):
        if idx < len(explicit_pairs):
            d_i, y_i = explicit_pairs[idx]
        else:
            d_i = rng.randint((1 << 128) + 1, MAX_UINT256 - 1)
            y_i = rng.randint(1 << 128, d_i - 1)

        out_below, tr_below = trace_muldiv(d_i - 1, y_i, d_i)
        out_exact, tr_exact = trace_muldiv(d_i, y_i, d_i)
        out_above, tr_above = trace_muldiv(d_i + 1, y_i, d_i)

        assert tr_below is not None and tr_exact is not None and tr_above is not None
        assert out_below == y_i - 1 == ((d_i - 1) * y_i) // d_i
        assert out_exact == y_i == (d_i * y_i) // d_i
        assert out_above == y_i == ((d_i + 1) * y_i) // d_i

        if tr_below.borrow:
            borrow_cases += 1
        else:
            no_borrow_cases += 1

    print(
        f"[PASS] PR #302 wide-product property verified across 2,000 pairs "
        f"(limb borrow=1: {borrow_cases}, borrow=0: {no_borrow_cases})."
    )
    print("ALL CHECKS PASSED")


if __name__ == "__main__":
    main()
