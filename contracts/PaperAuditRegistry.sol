// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

/// @title PaperAuditRegistry
/// @notice An append-only, public collection of published papers that PaperAudit
///         screening flagged for human review. Each entry is an *attestation*,
///         not a verdict of misconduct: it records that a specific file (by
///         content hash) was flagged at a point in time, and points to a full
///         off-chain evidence report by hash. Records are immutable once written.
/// @dev    Only flagged tiers are accepted: 1 = needs_review, 2 = high_concern.
///         "clear" screenings are never collected. Anyone may submit; the
///         submitter's address is stored so records are attributable, and the
///         off-chain report can be independently re-verified against the hashes.
contract PaperAuditRegistry {
    struct Record {
        bytes32 attestationHash; // SHA-256 of the canonical attestation JSON
        bytes32 contentHash;     // SHA-256 of the exact screened PDF bytes
        string  paperId;         // DOI, or "sha256:<hash>" when no DOI is known
        uint8   tier;            // 1 = needs_review, 2 = high_concern
        address submitter;
        uint64  timestamp;       // block time the record was written
        string  uri;             // optional pointer to the full report (IPFS/URL)
    }

    Record[] private records;

    /// @notice Record indices grouped by the screened file's content hash.
    mapping(bytes32 => uint256[]) private byContent;

    /// @notice Guards against submitting the identical attestation twice.
    mapping(bytes32 => bool) public seenAttestation;

    event PaperFlagged(
        uint256 indexed id,
        bytes32 indexed contentHash,
        bytes32 attestationHash,
        string paperId,
        uint8 tier,
        address indexed submitter
    );

    /// @notice Append a new attestation to the collection.
    /// @return id The index of the newly stored record.
    function submit(
        bytes32 attestationHash,
        bytes32 contentHash,
        string calldata paperId,
        uint8 tier,
        string calldata uri
    ) external returns (uint256 id) {
        require(tier == 1 || tier == 2, "tier must be needs_review(1) or high_concern(2)");
        require(attestationHash != bytes32(0), "empty attestation hash");
        require(!seenAttestation[attestationHash], "attestation already recorded");

        seenAttestation[attestationHash] = true;
        id = records.length;
        records.push(
            Record(
                attestationHash,
                contentHash,
                paperId,
                tier,
                msg.sender,
                uint64(block.timestamp),
                uri
            )
        );
        byContent[contentHash].push(id);
        emit PaperFlagged(id, contentHash, attestationHash, paperId, tier, msg.sender);
    }

    /// @notice Total number of records in the collection.
    function count() external view returns (uint256) {
        return records.length;
    }

    /// @notice Read a single record by index.
    function get(uint256 id) external view returns (Record memory) {
        require(id < records.length, "no such record");
        return records[id];
    }

    /// @notice All record indices that flagged a given file (by content hash).
    function recordsForContent(bytes32 contentHash) external view returns (uint256[] memory) {
        return byContent[contentHash];
    }
}
