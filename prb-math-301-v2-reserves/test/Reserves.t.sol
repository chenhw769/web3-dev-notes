// SPDX-License-Identifier: UNLICENSED
pragma solidity >=0.8.19;

import { Test } from "forge-std/src/Test.sol";
import { PRBMathAssertions } from "@prb/math/test/utils/Assertions.sol";
import { PRBMathUtils } from "@prb/math/test/utils/Utils.sol";
import { UD60x18, ud } from "@prb/math/src/UD60x18.sol";
import { IV2Pair, EmptyReserves, UnsupportedDecimals, token1PerToken0 } from "../src/Reserves.sol";

contract PairMock is IV2Pair {
    uint112 private reserve0;
    uint112 private reserve1;

    function set(uint112 x, uint112 y) external {
        reserve0 = x;
        reserve1 = y;
    }

    function getReserves() external view override returns (uint112, uint112, uint32) {
        return (reserve0, reserve1, 12345);
    }
}

contract ReserveTest is Test, PRBMathAssertions, PRBMathUtils {
    PairMock private pair = new PairMock();

    function readRatio(uint8 d0, uint8 d1) external view returns (UD60x18) {
        return token1PerToken0(pair, d0, d1);
    }

    function testForward() external {
        pair.set(2e18, 6000e6);
        (uint112 reserve0, uint112 reserve1, ) = pair.getReserves();
        // Runtime integer division, then an intentionally unscaled fixed-point division.
        assertEq(reserve1 / reserve0, 0);
        assertEq(ud(reserve1).div(ud(reserve0)), ud(3e9));
        assertEq(token1PerToken0(pair, 18, 6), ud(3000e18));
    }

    function testReverseFloor() external {
        pair.set(6000e6, 2e18);
        (uint112 reserve0, uint112 reserve1, ) = pair.getReserves();
        assertEq(reserve1 / reserve0, 333_333_333);
        assertEq(ud(reserve1).div(ud(reserve0)), ud(333_333_333_333_333_333_333_333_333));
        // After normalization, plain integer division loses the fractional part.
        uint256 scaled0 = uint256(reserve0) * 1e12;
        assertEq(uint256(reserve1) / scaled0, 0);
        assertEq(token1PerToken0(pair, 6, 18), ud(333_333_333_333_333));
    }

    function testSameDecimals() external {
        pair.set(3, 1);
        (uint112 reserve0, uint112 reserve1, ) = pair.getReserves();
        assertEq(ud(reserve1).div(ud(reserve0)), token1PerToken0(pair, 6, 6));
        assertTrue(ud(reserve1) != ud(uint256(reserve1) * 1e12));
        assertEq(token1PerToken0(pair, 6, 6), ud(333_333_333_333_333_333));
    }

    function testWideReserves() external {
        pair.set(1, type(uint112).max);
        assertEq(token1PerToken0(pair, 18, 0), ud(uint256(type(uint112).max) * 1e36));
    }

    function testBelowOneUnit() external {
        pair.set(type(uint112).max, 1);
        assertEq(token1PerToken0(pair, 0, 18), ud(0));
    }

    function testEmpty0() external {
        pair.set(0, 10);
        vm.expectRevert(EmptyReserves.selector);
        this.readRatio(18, 6);
    }

    function testEmpty1() external {
        pair.set(10, 0);
        vm.expectRevert(EmptyReserves.selector);
        this.readRatio(6, 18);
    }

    function testDecimals0TooLarge() external {
        pair.set(2, 3);
        vm.expectRevert(UnsupportedDecimals.selector);
        this.readRatio(19, 6);
    }

    function testDecimals1TooLarge() external {
        pair.set(2, 3);
        vm.expectRevert(UnsupportedDecimals.selector);
        this.readRatio(6, 255);
    }

    function testFuzzRatio(uint112 x, uint112 y, uint8 d0, uint8 d1) external {
        x = x == 0 ? 1 : x;
        y = y == 0 ? 1 : y;
        d0 %= 19;
        d1 %= 19;
        pair.set(x, y);
        uint256 q = token1PerToken0(pair, d0, d1).unwrap();
        uint256 num = uint256(y) * 10 ** uint256(d0) * 1e18;
        uint256 den = uint256(x) * 10 ** uint256(d1);
        assertLe(q * den, num);
        assertGt((q + 1) * den, num);
    }
}
