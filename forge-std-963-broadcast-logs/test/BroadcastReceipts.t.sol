// SPDX-License-Identifier: MIT OR Apache-2.0
// Adapted from foundry-rs/forge-std src/StdCheats.sol and test/StdCheats.t.sol
// Base commit: 429be6ed31a005436cf769b5919680a53d3cefac
// PR #963 commit: 89eea0a804f3f03ee63954c8bd8fb8caa042b06e
// Licensed under MIT OR Apache-2.0 (see LICENSE-MIT and LICENSE-APACHE).
pragma solidity >=0.8.13 <0.10.0;

interface Vm {
    function projectRoot() external view returns (string memory);
    function readFile(string calldata path) external view returns (string memory);
    function parseJson(string calldata json, string calldata key) external pure returns (bytes memory);
    function parseJsonType(string calldata json, string calldata key, string calldata typeDescription)
        external
        pure
        returns (bytes memory);
    function parseJsonTypeArray(string calldata json, string calldata key, string calldata typeDescription)
        external
        pure
        returns (bytes memory);
    function keyExistsJson(string calldata json, string calldata key) external view returns (bool);
    function parseAddress(string calldata stringifiedValue) external pure returns (address);
    function toString(uint256 value) external pure returns (string memory);
}

contract StdCheatsBroadcastHarness {
    Vm internal constant vm = Vm(address(uint160(uint256(keccak256("hevm cheat code")))));

    struct RawReceiptLog {
        address logAddress;
        bytes32 blockHash;
        bytes blockNumber;
        bytes data;
        bytes logIndex;
        bool removed;
        bytes32[] topics;
        bytes32 transactionHash;
        bytes transactionIndex;
        bytes transactionLogIndex;
    }

    struct RawReceipt {
        bytes32 blockHash;
        bytes blockNumber;
        address contractAddress;
        bytes cumulativeGasUsed;
        bytes effectiveGasPrice;
        address from;
        bytes gasUsed;
        RawReceiptLog[] logs;
        bytes logsBloom;
        bytes status;
        address to;
        bytes32 transactionHash;
        bytes transactionIndex;
    }

    struct ReceiptLog {
        address logAddress;
        bytes32 blockHash;
        uint256 blockNumber;
        bytes data;
        uint256 logIndex;
        bytes32[] topics;
        uint256 transactionIndex;
        uint256 transactionLogIndex;
        bool removed;
    }

    struct Receipt {
        bytes32 blockHash;
        uint256 blockNumber;
        address contractAddress;
        uint256 cumulativeGasUsed;
        uint256 effectiveGasPrice;
        address from;
        uint256 gasUsed;
        ReceiptLog[] logs;
        bytes logsBloom;
        uint256 status;
        address to;
        bytes32 transactionHash;
        uint256 transactionIndex;
    }

    string private constant _BROADCAST_RECEIPT_TYPE = "StdCheatsReceiptJson(bytes32 blockHash,uint256 blockNumber,"
        "string contractAddress,uint256 cumulativeGasUsed,uint256 effectiveGasPrice,address from,uint256 gasUsed,"
        "StdCheatsLogJson[] logs,bytes logsBloom,uint256 status,string to,bytes32 transactionHash,uint256 transactionIndex)"
        "StdCheatsLogJson(address address,bytes32 blockHash,uint256 blockNumber,bytes data,uint256 logIndex,"
        "bool removed,bytes32[] topics,bytes32 transactionHash,uint256 transactionIndex)";

    struct _BroadcastReceipt {
        bytes32 blockHash;
        uint256 blockNumber;
        string contractAddress;
        uint256 cumulativeGasUsed;
        uint256 effectiveGasPrice;
        address from;
        uint256 gasUsed;
        _BroadcastLog[] logs;
        bytes logsBloom;
        uint256 status;
        string to;
        bytes32 transactionHash;
        uint256 transactionIndex;
    }

    struct _BroadcastLog {
        address logAddress;
        bytes32 blockHash;
        uint256 blockNumber;
        bytes data;
        uint256 logIndex;
        bool removed;
        bytes32[] topics;
        bytes32 transactionHash;
        uint256 transactionIndex;
    }

    // --- Baseline (429be6ed) untyped readers ---

    function readReceiptsBaseline(string memory path) external view returns (Receipt[] memory) {
        string memory deployData = vm.readFile(path);
        bytes memory parsedDeployData = vm.parseJson(deployData, ".receipts");
        RawReceipt[] memory rawReceipts = abi.decode(parsedDeployData, (RawReceipt[]));
        return rawToConvertedReceipts(rawReceipts);
    }

    function readReceiptBaseline(string memory path, uint256 index) external view returns (Receipt memory) {
        string memory deployData = vm.readFile(path);
        string memory key = string(abi.encodePacked(".receipts[", vm.toString(index), "]"));
        bytes memory parsedDeployData = vm.parseJson(deployData, key);
        RawReceipt memory rawReceipt = abi.decode(parsedDeployData, (RawReceipt));
        return rawToConvertedReceipt(rawReceipt);
    }

    function decodeUntypedReceiptJson(string memory json, string memory key) external pure returns (Receipt memory) {
        bytes memory parsed = vm.parseJson(json, key);
        RawReceipt memory rawReceipt = abi.decode(parsed, (RawReceipt));
        return rawToConvertedReceipt(rawReceipt);
    }

    // --- Patched (PR #963, 89eea0a8) readers ---

    function readReceipts(string memory path) public view returns (Receipt[] memory) {
        string memory deployData = vm.readFile(path);
        if (_needsNamedLogDecoding(deployData, ".receipts[*]")) {
            bytes memory data = vm.parseJsonTypeArray(deployData, ".receipts", _BROADCAST_RECEIPT_TYPE);
            _BroadcastReceipt[] memory parsed = abi.decode(data, (_BroadcastReceipt[]));
            RawReceipt[] memory raw = new RawReceipt[](parsed.length);
            for (uint256 i; i < parsed.length; i++) {
                raw[i] = _toRawReceipt(parsed[i]);
            }
            return rawToConvertedReceipts(raw);
        }

        bytes memory parsedDeployData = vm.parseJson(deployData, ".receipts");
        RawReceipt[] memory rawReceipts = abi.decode(parsedDeployData, (RawReceipt[]));
        return rawToConvertedReceipts(rawReceipts);
    }

    function readReceipt(string memory path, uint256 index) public view returns (Receipt memory) {
        string memory deployData = vm.readFile(path);
        string memory key = string(abi.encodePacked(".receipts[", vm.toString(index), "]"));
        if (_needsNamedLogDecoding(deployData, key)) {
            bytes memory data = vm.parseJsonType(deployData, key, _BROADCAST_RECEIPT_TYPE);
            return rawToConvertedReceipt(_toRawReceipt(abi.decode(data, (_BroadcastReceipt))));
        }

        bytes memory parsedDeployData = vm.parseJson(deployData, key);
        RawReceipt memory rawReceipt = abi.decode(parsedDeployData, (RawReceipt));
        return rawToConvertedReceipt(rawReceipt);
    }

    function _needsNamedLogDecoding(string memory json, string memory key) private view returns (bool) {
        string memory firstLog = string.concat(key, ".logs[0]");
        return
            vm.keyExistsJson(json, firstLog) && !vm.keyExistsJson(json, string.concat(firstLog, ".transactionLogIndex"));
    }

    function _toRawReceipt(_BroadcastReceipt memory parsed) private pure returns (RawReceipt memory raw) {
        raw.blockHash = parsed.blockHash;
        raw.blockNumber = abi.encode(parsed.blockNumber);
        raw.contractAddress = _receiptAddress(parsed.contractAddress);
        raw.cumulativeGasUsed = abi.encode(parsed.cumulativeGasUsed);
        raw.effectiveGasPrice = abi.encode(parsed.effectiveGasPrice);
        raw.from = parsed.from;
        raw.gasUsed = abi.encode(parsed.gasUsed);
        raw.logsBloom = parsed.logsBloom;
        raw.status = abi.encode(parsed.status);
        raw.to = _receiptAddress(parsed.to);
        raw.transactionHash = parsed.transactionHash;
        raw.transactionIndex = abi.encode(parsed.transactionIndex);
        raw.logs = new RawReceiptLog[](parsed.logs.length);
        for (uint256 i; i < parsed.logs.length; i++) {
            _BroadcastLog memory entry = parsed.logs[i];
            RawReceiptLog memory log = raw.logs[i];
            log.logAddress = entry.logAddress;
            log.blockHash = entry.blockHash;
            log.blockNumber = abi.encode(entry.blockNumber);
            log.data = entry.data;
            log.logIndex = abi.encode(entry.logIndex);
            log.removed = entry.removed;
            log.topics = entry.topics;
            log.transactionHash = entry.transactionHash;
            log.transactionIndex = abi.encode(entry.transactionIndex);
            log.transactionLogIndex = abi.encode(i);
        }
    }

    function _receiptAddress(string memory value) private pure returns (address) {
        return keccak256(bytes(value)) == keccak256("null") ? address(0) : vm.parseAddress(value);
    }

    function rawToConvertedReceipts(RawReceipt[] memory rawReceipts) internal pure returns (Receipt[] memory) {
        Receipt[] memory receipts = new Receipt[](rawReceipts.length);
        for (uint256 i; i < rawReceipts.length; i++) {
            receipts[i] = rawToConvertedReceipt(rawReceipts[i]);
        }
        return receipts;
    }

    function rawToConvertedReceipt(RawReceipt memory rawReceipt) internal pure returns (Receipt memory) {
        Receipt memory receipt;
        receipt.blockHash = rawReceipt.blockHash;
        receipt.to = rawReceipt.to;
        receipt.from = rawReceipt.from;
        receipt.contractAddress = rawReceipt.contractAddress;
        receipt.effectiveGasPrice = _bytesToUint(rawReceipt.effectiveGasPrice);
        receipt.cumulativeGasUsed = _bytesToUint(rawReceipt.cumulativeGasUsed);
        receipt.gasUsed = _bytesToUint(rawReceipt.gasUsed);
        receipt.status = _bytesToUint(rawReceipt.status);
        receipt.transactionIndex = _bytesToUint(rawReceipt.transactionIndex);
        receipt.blockNumber = _bytesToUint(rawReceipt.blockNumber);
        receipt.logs = rawToConvertedReceiptLogs(rawReceipt.logs);
        receipt.logsBloom = rawReceipt.logsBloom;
        receipt.transactionHash = rawReceipt.transactionHash;
        return receipt;
    }

    function rawToConvertedReceiptLogs(RawReceiptLog[] memory rawLogs) internal pure returns (ReceiptLog[] memory) {
        ReceiptLog[] memory logs = new ReceiptLog[](rawLogs.length);
        for (uint256 i; i < rawLogs.length; i++) {
            logs[i].logAddress = rawLogs[i].logAddress;
            logs[i].blockHash = rawLogs[i].blockHash;
            logs[i].blockNumber = _bytesToUint(rawLogs[i].blockNumber);
            logs[i].data = rawLogs[i].data;
            logs[i].logIndex = _bytesToUint(rawLogs[i].logIndex);
            logs[i].topics = rawLogs[i].topics;
            logs[i].transactionIndex = _bytesToUint(rawLogs[i].transactionIndex);
            logs[i].transactionLogIndex = _bytesToUint(rawLogs[i].transactionLogIndex);
            logs[i].removed = rawLogs[i].removed;
        }
        return logs;
    }

    function _bytesToUint(bytes memory b) private pure returns (uint256) {
        require(b.length <= 32, "StdCheats _bytesToUint(bytes): Bytes length exceeds 32.");
        return abi.decode(abi.encodePacked(new bytes(32 - b.length), b), (uint256));
    }
}

contract BroadcastReceiptsTest is StdCheatsBroadcastHarness {
    function _currentFixture() private view returns (string memory) {
        return string.concat(vm.projectRoot(), "/fixtures/broadcast-receipts.json");
    }

    function _legacyFixture() private view returns (string memory) {
        return string.concat(vm.projectRoot(), "/fixtures/legacy-receipt.json");
    }

    function test_BaselineReadsEmptyLogDeploymentReceipt() public view {
        Receipt memory deployReceipt = this.readReceiptBaseline(_currentFixture(), 0);
        require(deployReceipt.to == address(0), "deploy to must be address(0)");
        require(deployReceipt.contractAddress == 0x5FbDB2315678afecb367f032d93F642f64180aa3, "contractAddress mismatch");
        require(deployReceipt.logs.length == 0, "deploy logs must be empty");
    }

    function test_BaselineRevertsOnCurrentReceiptWithLogs() public view {
        string memory path = _currentFixture();
        try this.readReceiptBaseline(path, 1) {
            revert("expected baseline readReceipt(path, 1) to revert");
        } catch {}

        try this.readReceiptsBaseline(path) {
            revert("expected baseline readReceipts(path) to revert");
        } catch {}
    }

    function test_AlphabeticalShiftAloneRevertsEvenOnEmptyDataLog() public view {
        // Only logs[1] (`data: "0x"` — inferred as dynamic `bytes`), yet `blockTimestamp`
        // shifts `data` -> slot 4 (`logIndex`) and `logIndex` (`bytes`) -> slot 5 (`bool removed`).
        string memory emptyDataLogOnly =
            '{"receipts":[{"blockHash":"0x1f0f47e2c1bf554fe65d659b2963690c5d458a8e78c302b50d20c28974f157c4",'
            '"blockNumber":"0x2","contractAddress":null,"cumulativeGasUsed":"0xbcca","effectiveGasPrice":"0x34350696",'
            '"from":"0xf39fd6e51aad88f6f4ce6ab8827279cfffb92266","gasUsed":"0x5e65","logs":[{"address":'
            '"0x5fbdb2315678afecb367f032d93f642f64180aa3","blockHash":'
            '"0x1f0f47e2c1bf554fe65d659b2963690c5d458a8e78c302b50d20c28974f157c4","blockNumber":"0x2",'
            '"blockTimestamp":"0x6b3358d7","data":"0x","logIndex":"0x3","removed":false,'
            '"topics":["0xdfd517ed69f8a0a57d49fe494e4864fac3cfe3585c14c0bfddf39f72463ec3fd"],"transactionHash":'
            '"0xd689a6eb88c0f8a5555c33458c4502a2fc81c338c0c0787f21ea3cbfcfbe0695","transactionIndex":"0x1"}],'
            '"logsBloom":"0x00","status":"0x1","to":"0x5fbdb2315678afecb367f032d93f642f64180aa3","transactionHash":'
            '"0xd689a6eb88c0f8a5555c33458c4502a2fc81c338c0c0787f21ea3cbfcfbe0695","transactionIndex":"0x1"}]}';

        try this.decodeUntypedReceiptJson(emptyDataLogOnly, ".receipts[0]") {
            revert("expected alphabetical shift from blockTimestamp to revert ABI decode");
        } catch {}
    }

    function test_UntypedParseJsonRevertsOn32ByteDataEvenWithLegacyKeys() public view {
        // Exact 10 legacy log keys (no blockTimestamp, explicit transactionLogIndex),
        // but event data is a single 32-byte ABI word (uint256(42)) -> inferred as static bytes32!
        string memory alignedLegacyKeys =
            '{"receipts":[{"blockHash":"0x1f0f47e2c1bf554fe65d659b2963690c5d458a8e78c302b50d20c28974f157c4",'
            '"blockNumber":"0x2","contractAddress":null,"cumulativeGasUsed":"0xbcca","effectiveGasPrice":"0x34350696",'
            '"from":"0xf39fd6e51aad88f6f4ce6ab8827279cfffb92266","gasUsed":"0x5e65","logs":[{"address":'
            '"0x5fbdb2315678afecb367f032d93f642f64180aa3","blockHash":'
            '"0x1f0f47e2c1bf554fe65d659b2963690c5d458a8e78c302b50d20c28974f157c4","blockNumber":"0x2","data":'
            '"0x000000000000000000000000000000000000000000000000000000000000002a","logIndex":"0x2","removed":false,'
            '"topics":["0xbb801946a54e9250bc62da1fd82a2822a5000b16fe1418226eb99462d982a1ee"],"transactionHash":'
            '"0xd689a6eb88c0f8a5555c33458c4502a2fc81c338c0c0787f21ea3cbfcfbe0695","transactionIndex":"0x1",'
            '"transactionLogIndex":"0x0"}],"logsBloom":"0x00","status":"0x1","to":'
            '"0x5fbdb2315678afecb367f032d93f642f64180aa3","transactionHash":'
            '"0xd689a6eb88c0f8a5555c33458c4502a2fc81c338c0c0787f21ea3cbfcfbe0695","transactionIndex":"0x1"}]}';

        try this.decodeUntypedReceiptJson(alignedLegacyKeys, ".receipts[0]") {
            revert("expected 32-byte hex data inference as bytes32 to revert dynamic bytes decode");
        } catch {}
    }

    function test_PatchedReadReceiptAndReadReceiptsDecodeCurrentLogs() public view {
        string memory path = _currentFixture();
        Receipt memory receipt = readReceipt(path, 1);
        require(receipt.contractAddress == address(0), "call contractAddress");
        require(receipt.to == 0x5FbDB2315678afecb367f032d93F642f64180aa3, "call to");
        require(receipt.status == 1, "status");
        require(receipt.gasUsed == 24165, "gasUsed");
        require(receipt.cumulativeGasUsed == 48330, "cumulativeGasUsed");
        require(receipt.logs.length == 2, "logs length");

        ReceiptLog memory first = receipt.logs[0];
        require(first.logAddress == receipt.to, "first logAddress");
        require(first.topics[0] == keccak256("Recorded(uint256,uint256)"), "Recorded topic0");
        require(first.topics[1] == bytes32(uint256(7)), "Recorded topic1");
        require(keccak256(first.data) == keccak256(abi.encode(uint256(42))), "Recorded 32B data");
        require(first.logIndex == 2, "first block-wide logIndex");
        require(first.transactionIndex == 1, "first transactionIndex");
        require(first.transactionLogIndex == 0, "first derived transactionLogIndex");

        ReceiptLog memory second = receipt.logs[1];
        require(second.topics[0] == keccak256("Completed(uint256)"), "Completed topic0");
        require(second.data.length == 0, "Completed empty data");
        require(second.logIndex == 3, "second block-wide logIndex");
        require(second.transactionLogIndex == 1, "second derived transactionLogIndex");

        Receipt[] memory receipts = readReceipts(path);
        require(receipts.length == 2, "2 receipts");
        require(receipts[0].contractAddress == receipts[1].to, "deploy matches call target");
        require(keccak256(abi.encode(receipts[0])) == keccak256(abi.encode(readReceipt(path, 0))), "r0 match");
        require(keccak256(abi.encode(receipts[1])) == keccak256(abi.encode(receipt)), "r1 match");
    }

    function test_PatchedPreservesLegacyExplicitTransactionLogIndexPath() public view {
        Receipt[] memory legacy = readReceipts(_legacyFixture());
        require(legacy.length == 1, "legacy length");
        require(legacy[0].logs[0].transactionIndex == 1, "legacy txIndex");
        require(legacy[0].logs[0].transactionLogIndex == 0, "legacy explicit txLogIndex");
        require(legacy[0].logs[0].data.length == 96, "legacy 96B dynamic string data");
    }
}
