"""Reproduce the two PR #519 arithmetic paths offline. No SDK or RPC needed."""

import math


def in_bounds(q: int, a: int, b: int) -> bool:
    return q >= 0 and q**2 * a <= (b << 192) < (q + 1) ** 2 * a


def main() -> None:
    a = 10**18
    for delta in (-1, 0, 1):
        b = a + delta
        # Both commits start with this integer quotient.
        ratioX192 = (b << 192) // a
        baseline = int(math.sqrt(ratioX192))
        fixed = math.isqrt(ratioX192)
        old_ok = in_bounds(baseline, a, b)
        new_ok = in_bounds(fixed, a, b)

        print(f"b = a {delta:+d}   (a = {a})")
        print(f"  ratioX192 - 2**192 = {ratioX192 - (1 << 192):+d}")
        print(f"  float(ratioX192)   = {float(ratioX192).hex()}")
        print(f"  738d33f   {baseline}   bounds={old_ok}")
        print(f"  5457003   {fixed}   bounds={new_ok}")
        print(f"  fixed - 2**96 = {fixed - (1 << 96):+,d}\n")

        if not new_ok or old_ok != (delta == 0) or baseline != 1 << 96:
            raise AssertionError("Unexpected result for this binary64 example.")


if __name__ == "__main__":
    main()
