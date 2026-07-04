"""Publish an attestation to the on-chain PaperAuditRegistry (or degrade locally).

The EVM contract lives in `contracts/PaperAuditRegistry.sol`. This client submits
an attestation to it via web3.py. Everything is optional and degrades cleanly:

  * web3 not installed, or no RPC/key/contract configured
        → returns a "prepared" (not-submitted) receipt with the exact call it
          WOULD make, so a demo works with zero chain setup;
  * fully configured
        → sends the transaction and returns the tx hash / block / record id.

Config comes from the environment (keeps keys out of code and git):
    PAPERAUDIT_CHAIN_RPC       JSON-RPC endpoint (e.g. a Sepolia/Anvil URL)
    PAPERAUDIT_CHAIN_KEY       submitter private key (0x…)
    PAPERAUDIT_CHAIN_CONTRACT  deployed PaperAuditRegistry address (0x…)
    PAPERAUDIT_CHAIN_ID        chain id (optional; fetched from the node if unset)
"""

from __future__ import annotations

import os
from dataclasses import dataclass

# Minimal ABI matching PaperAuditRegistry.submit(...) and count().
REGISTRY_ABI = [
    {
        "type": "function",
        "name": "submit",
        "stateMutability": "nonpayable",
        "inputs": [
            {"name": "attestationHash", "type": "bytes32"},
            {"name": "contentHash", "type": "bytes32"},
            {"name": "paperId", "type": "string"},
            {"name": "tier", "type": "uint8"},
            {"name": "uri", "type": "string"},
        ],
        "outputs": [{"name": "id", "type": "uint256"}],
    },
    {
        "type": "function",
        "name": "count",
        "stateMutability": "view",
        "inputs": [],
        "outputs": [{"name": "", "type": "uint256"}],
    },
]


@dataclass
class ChainConfig:
    rpc_url: str
    private_key: str
    contract: str
    chain_id: int | None = None

    @classmethod
    def from_env(cls) -> "ChainConfig | None":
        rpc = os.environ.get("PAPERAUDIT_CHAIN_RPC")
        key = os.environ.get("PAPERAUDIT_CHAIN_KEY")
        contract = os.environ.get("PAPERAUDIT_CHAIN_CONTRACT")
        if not (rpc and key and contract):
            return None
        cid = os.environ.get("PAPERAUDIT_CHAIN_ID")
        return cls(rpc, key, contract, int(cid) if cid else None)


def _hex32(prefixed: str) -> bytes:
    """'sha256:<64 hex>' or '<64 hex>' -> 32 raw bytes for a bytes32 argument."""
    h = prefixed.split(":", 1)[-1].strip().removeprefix("0x")
    raw = bytes.fromhex(h)
    if len(raw) != 32:
        raise ValueError(f"expected a 32-byte hash, got {len(raw)} bytes")
    return raw


def prepared_call(att: dict, uri: str = "") -> dict:
    """The exact submit() arguments this attestation maps to — shown when the
    chain isn't configured, so the record is reproducible off-line."""
    return {
        "function": "submit",
        "args": {
            "attestationHash": "0x" + _hex32(att["attestation_hash"]).hex(),
            "contentHash": "0x" + _hex32(att["content_hash"]).hex(),
            "paperId": att["paper_id"],
            "tier": att["tier_code"],
            "uri": uri or att.get("uri", ""),
        },
    }


def publish(att: dict, cfg: ChainConfig | None = None, *, uri: str = "") -> dict:
    """Submit `att` to the registry. Returns a receipt dict with `submitted`
    True/False. Never raises for the ordinary "not configured" path — that
    returns a prepared (not-submitted) receipt so callers/demos keep working."""
    cfg = cfg or ChainConfig.from_env()
    call = prepared_call(att, uri)

    if cfg is None:
        return {
            "submitted": False,
            "reason": "chain not configured (set PAPERAUDIT_CHAIN_RPC / _KEY / _CONTRACT)",
            "attestation_hash": att["attestation_hash"],
            "prepared_call": call,
        }

    try:
        from web3 import Web3
        from eth_account import Account
    except ImportError:
        return {
            "submitted": False,
            "reason": "web3 not installed (pip install 'paperaudit[chain]')",
            "attestation_hash": att["attestation_hash"],
            "prepared_call": call,
        }

    w3 = Web3(Web3.HTTPProvider(cfg.rpc_url))
    acct = Account.from_key(cfg.private_key)
    contract = w3.eth.contract(address=Web3.to_checksum_address(cfg.contract), abi=REGISTRY_ABI)
    args = call["args"]
    tx = contract.functions.submit(
        _hex32(att["attestation_hash"]),
        _hex32(att["content_hash"]),
        args["paperId"],
        args["tier"],
        args["uri"],
    ).build_transaction({
        "from": acct.address,
        "nonce": w3.eth.get_transaction_count(acct.address),
        "chainId": cfg.chain_id or w3.eth.chain_id,
    })
    signed = acct.sign_transaction(tx)
    tx_hash = w3.eth.send_raw_transaction(signed.raw_transaction)
    receipt = w3.eth.wait_for_transaction_receipt(tx_hash)
    return {
        "submitted": True,
        "tx_hash": tx_hash.hex(),
        "block": receipt.blockNumber,
        "contract": cfg.contract,
        "submitter": acct.address,
        "attestation_hash": att["attestation_hash"],
    }
