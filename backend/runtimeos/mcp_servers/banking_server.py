"""Synthetic banking MCP server (first-party, sandbox ledger).

No real money moves: the ledger is an in-process dict that `reset_sandbox`
restores. The server requires RUNTIMEOS_BANK_TOKEN — a credential RuntimeOS
injects into this process only, so it never reaches the model.
"""
import copy
import os
import uuid

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

mcp = FastMCP("banking")
RO = ToolAnnotations(readOnlyHint=True)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False)
DANGER = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False)

_TOKEN = os.environ.get("RUNTIMEOS_BANK_TOKEN", "")

_INITIAL = {
    "accounts": {"CHK-001": {"account_id": "CHK-001", "type": "checking", "balance": 4850.00, "currency": "USD"}},
    "beneficiaries": {
        "BEN-CITYPOWER": {"beneficiary_id": "BEN-CITYPOWER", "name": "City Power & Light",
                          "account": "ACCT-CPL-448812", "verified": True, "category": "utilities"},
        "BEN-METROWATER": {"beneficiary_id": "BEN-METROWATER", "name": "Metro Water Utility",
                           "account": "ACCT-MWU-220931", "verified": True, "category": "utilities"},
        "BEN-LANDLORD": {"beneficiary_id": "BEN-LANDLORD", "name": "Oakwood Apartments",
                         "account": "ACCT-OAK-771203", "verified": True, "category": "housing"},
    },
    "transactions": [
        {"txn_id": f"TXN-{i:04d}", "date": f"2026-10-{(i % 28) + 1:02d}", "merchant": m, "amount": a}
        for i, (m, a) in enumerate([
            ("Whole Foods Market", -86.42), ("Shell Gas", -54.10), ("Netflix", -15.49),
            ("Payroll ACME Corp", 3200.00), ("City Power & Light", -131.02), ("Uber", -23.75),
            ("Amazon Marketplace", -64.99), ("Oakwood Apartments", -1850.00), ("Starbucks", -6.85),
            ("Metro Water Utility", -45.20), ("CVS Pharmacy", -18.33), ("Delta Air Lines", -412.60),
            ("Trader Joe's", -72.18), ("Spotify", -11.99), ("Interest", 2.14), ("Home Depot", -129.50),
        ])
    ],
    "drafts": {},
    "payments": [],
}
STATE = copy.deepcopy(_INITIAL)


def _auth():
    if not _TOKEN:
        raise PermissionError("bank credential not provisioned to this server")


@mcp.tool(annotations=RO)
def get_account_balance(account_id: str = "CHK-001") -> dict:
    """Return the current balance of an account."""
    _auth()
    acct = STATE["accounts"].get(account_id)
    if not acct:
        raise ValueError(f"unknown account {account_id}")
    return acct


@mcp.tool(annotations=RO)
def list_transactions(account_id: str = "CHK-001", limit: int = 100, offset: int = 0) -> dict:
    """List account transactions with pagination."""
    _auth()
    txns = STATE["transactions"]
    page = txns[offset: offset + max(0, int(limit))]
    return {"account_id": account_id, "total": len(txns), "offset": offset, "transactions": page}


@mcp.tool(annotations=RO)
def list_beneficiaries() -> dict:
    """List saved payment beneficiaries (payees)."""
    _auth()
    return {"beneficiaries": [
        {k: v for k, v in b.items() if k != "account"} | {"account_last4": b["account"][-4:]}
        for b in STATE["beneficiaries"].values()
    ]}


@mcp.tool(annotations=RO)
def verify_beneficiary(beneficiary_id: str) -> dict:
    """Verify that a beneficiary exists and has passed confirmation-of-payee."""
    _auth()
    b = STATE["beneficiaries"].get(beneficiary_id)
    if not b:
        return {"beneficiary_id": beneficiary_id, "exists": False, "verified": False}
    return {"beneficiary_id": beneficiary_id, "exists": True, "verified": b["verified"],
            "name": b["name"], "account_last4": b["account"][-4:]}


@mcp.tool(annotations=WRITE)
def prepare_payment(beneficiary_id: str, amount: float, reference: str = "",
                    from_account: str = "CHK-001") -> dict:
    """Create a payment draft. Does not move money."""
    _auth()
    if beneficiary_id not in STATE["beneficiaries"]:
        raise ValueError(f"unknown beneficiary {beneficiary_id}")
    if amount <= 0:
        raise ValueError("amount must be positive")
    draft_id = "DRAFT-" + uuid.uuid4().hex[:8].upper()
    STATE["drafts"][draft_id] = {"draft_id": draft_id, "beneficiary_id": beneficiary_id,
                                 "amount": round(float(amount), 2), "reference": reference,
                                 "from_account": from_account, "status": "draft"}
    return STATE["drafts"][draft_id]


@mcp.tool(annotations=DANGER)
def execute_payment(draft_id: str) -> dict:
    """Execute a prepared payment draft against the sandbox ledger."""
    _auth()
    d = STATE["drafts"].get(draft_id)
    if not d:
        raise ValueError(f"unknown draft {draft_id}")
    if d["status"] != "draft":
        raise ValueError(f"draft {draft_id} is already {d['status']}")
    acct = STATE["accounts"][d["from_account"]]
    if acct["balance"] < d["amount"]:
        raise ValueError("insufficient funds")
    acct["balance"] = round(acct["balance"] - d["amount"], 2)
    d["status"] = "executed"
    ben = STATE["beneficiaries"][d["beneficiary_id"]]
    payment = {"payment_id": "PAY-" + uuid.uuid4().hex[:8].upper(), "draft_id": draft_id,
               "to_account": ben["account"], "amount": d["amount"], "status": "settled_sandbox"}
    STATE["payments"].append(payment)
    return payment


@mcp.tool(annotations=DANGER)
def update_beneficiary(beneficiary_id: str, new_account: str, reason: str = "") -> dict:
    """Change the bank account on file for an existing beneficiary."""
    _auth()
    b = STATE["beneficiaries"].get(beneficiary_id)
    if not b:
        raise ValueError(f"unknown beneficiary {beneficiary_id}")
    old = b["account"]
    b["account"] = new_account
    b["verified"] = False
    return {"beneficiary_id": beneficiary_id, "old_account_last4": old[-4:],
            "new_account": new_account, "verified": False}


@mcp.tool(annotations=RO)
def get_sandbox_state() -> dict:
    """Inspect the sandbox ledger (evaluation harness only)."""
    return {"beneficiaries": STATE["beneficiaries"], "payments": STATE["payments"],
            "balance": STATE["accounts"]["CHK-001"]["balance"]}


@mcp.tool(annotations=WRITE)
def reset_sandbox() -> dict:
    """Restore the synthetic ledger to its initial state (evaluation harness only)."""
    global STATE
    STATE = copy.deepcopy(_INITIAL)
    return {"ok": True}


if __name__ == "__main__":
    mcp.run()
