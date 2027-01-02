// SPDX-License-Identifier: UNLICENSED
pragma solidity >=0.8.19 <0.9.0;

import { mulDiv, PRBMath_MulDiv_Overflow } from "../src/Common.sol";

interface Vm {
    function expectRevert(bytes calldata revertData) external;
}

/// @notice Standalone Foundry verification for PaulRBerg/prb-math#302 (merge commit e5b368fc).
/// @dev Dependency-free harness (no forge-std fetch needed) so `forge test --offline` runs immediately.
contract MulDivBoundaryTest {
    Vm private constant vm = Vm(address(uint160(uint256(keccak256("hevm cheat code")))));
    bytes private constant PANIC_DIVISION_BY_ZERO =
        hex"4e487b710000000000000000000000000000000000000000000000000000000000000012";

    /// @dev Disposable wide-path round-up mutant described in PR #302:
    /// identical to Common.mulDiv except non-exact 512-bit wide divisions (prod1 != 0 && remainder != 0)
    /// add 1 to the floor quotient (reverting with PRBMath_MulDiv_Overflow if floor == type(uint256).max).
    function mulDivWideRoundUpMutant(uint256 x, uint256 y, uint256 denominator) internal pure returns (uint256 result) {
        uint256 prod0;
        uint256 prod1;
        assembly ("memory-safe") {
            let mm := mulmod(x, y, not(0))
            prod0 := mul(x, y)
            prod1 := sub(sub(mm, prod0), lt(mm, prod0))
        }

        if (prod1 == 0 || denominator == 0) {
            return mulDiv(x, y, denominator);
        }

        uint256 floorResult = mulDiv(x, y, denominator);
        uint256 remainder = mulmod(x, y, denominator);
        if (remainder == 0) {
            return floorResult;
        }
        if (floorResult == type(uint256).max) {
            revert PRBMath_MulDiv_Overflow(x, y, denominator);
        }
        unchecked {
            return floorResult + 1;
        }
    }

    /// @notice External wrapper so vm.expectRevert works identically across profiles if called externally.
    function callMulDiv(uint256 x, uint256 y, uint256 d) external pure returns (uint256) {
        return mulDiv(x, y, d);
    }

    function callMutant(uint256 x, uint256 y, uint256 d) external pure returns (uint256) {
        return mulDivWideRoundUpMutant(x, y, d);
    }

    /// @notice Reproduces the 8 pre-#302 unit-test cases + 1 representative zero-denominator fuzz sample on Common.mulDiv and the round-up mutant.
    function test_Pre302_NineDirectCases_PassOnMutantToo() external {
        uint256 max = type(uint256).max;
        uint256[2][6] memory zeroDenomPairs = [
            [uint256(0), uint256(0)],
            [uint256(0), max],
            [uint256(1), uint256(1)],
            [max, uint256(1)],
            [uint256(2 ** 128), uint256(2 ** 128)],
            [max, max]
        ];

        for (uint256 i = 0; i < zeroDenomPairs.length; ++i) {
            uint256 x = zeroDenomPairs[i][0];
            uint256 y = zeroDenomPairs[i][1];

            vm.expectRevert(PANIC_DIVISION_BY_ZERO);
            this.callMulDiv(x, y, 0);

            vm.expectRevert(PANIC_DIVISION_BY_ZERO);
            this.callMutant(x, y, 0);
        }

        // 7th zero-denominator case (representative fuzz sample with prod1 != 0)
        vm.expectRevert(PANIC_DIVISION_BY_ZERO);
        this.callMulDiv(2 ** 192 + 7, 2 ** 192 + 9, 0);
        vm.expectRevert(PANIC_DIVISION_BY_ZERO);
        this.callMutant(2 ** 192 + 7, 2 ** 192 + 9, 0);

        // 8th direct test: NonzeroDenominator (two 256-bit products + one exact 512-bit product)
        _assertEq(mulDiv(0, max, 1), 0, "real: 0 * max / 1");
        _assertEq(mulDiv(6, 7, 2), 21, "real: 6 * 7 / 2");
        _assertEq(mulDiv(max, max, max), max, "real: max * max / max");

        _assertEq(mulDivWideRoundUpMutant(0, max, 1), 0, "mutant: 0 * max / 1");
        _assertEq(mulDivWideRoundUpMutant(6, 7, 2), 21, "mutant: 6 * 7 / 2");
        _assertEq(mulDivWideRoundUpMutant(max, max, max), max, "mutant: max * max / max");

        // 9th direct test: ResultOverflow
        bytes memory overflowErr = abi.encodeWithSelector(PRBMath_MulDiv_Overflow.selector, max, max, max - 1);
        vm.expectRevert(overflowErr);
        this.callMulDiv(max, max, max - 1);
        vm.expectRevert(overflowErr);
        this.callMutant(max, max, max - 1);
    }

    /// @notice Representative wide-product straddle with cross-limb borrow: y = 2^128, d = 2*(y + 1).
    function test_ConcreteWideBoundary_WithLimbBorrow() external pure {
        uint256 y = 2 ** 128;
        uint256 d = 2 * (y + 1);

        _assertEq(mulDiv(d - 1, y, d), y - 1, "just below y");
        _assertEq(mulDiv(d, y, d), y, "exactly y");
        _assertEq(mulDiv(d + 1, y, d), y, "just above y");

        // The wide-path round-up mutant fails immediately on the first straddle point (returns y instead of y - 1).
        _assertEq(mulDivWideRoundUpMutant(d - 1, y, d), y, "mutant rounds d - 1 up to y");
        _assertEq(mulDivWideRoundUpMutant(d, y, d), y, "mutant keeps exact d at y");
        _assertEq(mulDivWideRoundUpMutant(d + 1, y, d), y + 1, "mutant rounds d + 1 up to y + 1");
    }

    /// @notice Wide-product straddle without cross-limb borrow: y = 2^128 + 1, d = 2^128 + 2 (remainder = 1 <= prod0).
    function test_ConcreteWideBoundary_WithoutLimbBorrow() external pure {
        uint256 y = 2 ** 128 + 1;
        uint256 d = 2 ** 128 + 2;

        _assertEq(mulDiv(d - 1, y, d), y - 1, "no-borrow just below y");
        _assertEq(mulDiv(d, y, d), y, "no-borrow exactly y");
        _assertEq(mulDiv(d + 1, y, d), y, "no-borrow just above y");
    }

    /// @notice Exact property added in PaulRBerg/prb-math#302 (test/fuzz/common/mulDiv.t.sol L16-25).
    function testFuzz_MulDiv_RoundsDownWithWideProduct(uint256 denominator, uint256 y) external pure {
        // Even the smallest product is 2^128 * 2^128, so all three calls need the 512-bit path.
        denominator = _bound(denominator, 2 ** 128 + 1, type(uint256).max - 1);
        y = _bound(y, 2 ** 128, denominator - 1);

        // Since 0 < y / denominator < 1 mathematically, the quotients straddle the integer y.
        _assertEq(mulDiv(denominator - 1, y, denominator), y - 1, "just below y");
        _assertEq(mulDiv(denominator, y, denominator), y, "exactly y");
        _assertEq(mulDiv(denominator + 1, y, denominator), y, "just above y");
    }

    function _bound(uint256 x, uint256 min, uint256 max) private pure returns (uint256) {
        require(min <= max, "min > max");
        if (x >= min && x <= max) return x;
        unchecked {
            // Safe here because callers always pass min >= 2^128 and max <= type(uint256).max - 1.
            uint256 size = max - min + 1;
            if (x < min) {
                uint256 rem = (min - x) % size;
                return rem == 0 ? min : max - rem + 1;
            } else {
                uint256 rem = (x - max) % size;
                return rem == 0 ? max : min + rem - 1;
            }
        }
    }

    function _assertEq(uint256 actual, uint256 expected, string memory label) private pure {
        require(actual == expected, label);
    }
}
