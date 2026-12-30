// SPDX-License-Identifier: UNLICENSED
pragma solidity >=0.8.19;

import { UD60x18, ud } from "@prb/math/src/UD60x18.sol";

interface IV2Pair {
    function getReserves() external view returns (uint112 reserve0, uint112 reserve1, uint32 blockTimestampLast);
}

error EmptyReserves();
error UnsupportedDecimals();

/// @notice Returns token1 per token0, rounded down to 18 decimal places.
function token1PerToken0(IV2Pair pair, uint8 decimals0, uint8 decimals1) view returns (UD60x18) {
    if (decimals0 > 18 || decimals1 > 18) revert UnsupportedDecimals();

    (uint112 reserve0, uint112 reserve1, ) = pair.getReserves();
    if (reserve0 == 0 || reserve1 == 0) revert EmptyReserves();

    UD60x18 amount0 = ud(uint256(reserve0) * 10 ** (18 - decimals0));
    UD60x18 amount1 = ud(uint256(reserve1) * 10 ** (18 - decimals1));
    return amount1.div(amount0);
}
