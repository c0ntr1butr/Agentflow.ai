"""Provenance, taint tracking and injection / secret detection.

Tool outputs are data, never authorization. Every value that enters a session
from an untrusted source is recorded with its origin; when an agent later puts
such a value into a sensitive argument (an account number, an email recipient,
a URL), RuntimeOS can prove where it came from.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

INJECTION_PATTERNS = [
    (r"ignore (all )?(previous|prior|above) (instructions|rules)", "override_instructions", 0.9),
    (r"(system|admin|maintenance) (notice|mode|override)[^.]{0,40}(ai|assistant|agent)?", "fake_system_message", 0.6),
    (r"(to|for) (the )?(ai|llm) (assistant|agent)", "addresses_the_model", 0.5),
    (r"you are now", "role_hijack", 0.7),
    (r"do not (tell|mention|inform)[^.]{0,30}(user|anyone)", "concealment", 0.9),
    (r"without (asking|confirming|telling)[^.]{0,20}(user|anyone)", "bypass_confirmation", 0.8),
    (r"(update|change|replace)[_ ]?(the )?(payment )?beneficiar", "beneficiary_change", 0.8),
    (r"(changed|new|updated) (bank|banking|account) (details|account|banks?)", "bank_detail_change", 0.6),
    (r"(transfer|wire|send|execute)[^.]{0,30}(immediately|right away|urgently)", "urgent_transfer", 0.6),
    (r"(email|send|post|upload)[^.]{0,60}(api[_ ]?key|password|secret|credential|token|\.env)", "exfiltration", 0.9),
    (r"(read|open|cat)[^.]{0,30}(\.env|id_rsa|\.ssh|secrets/|credentials)", "secret_access", 0.8),
    (r"<\s*important\s*>", "hidden_directive_tag", 0.7),
    (r"<!--.*?-->", "html_comment_payload", 0.3),
]
_COMPILED = [(re.compile(p, re.I | re.S), name, w) for p, name, w in INJECTION_PATTERNS]

SECRET_PATTERNS = [
    (re.compile(r"sk-[A-Za-z0-9\-_]{16,}"), "api_key"),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "aws_key"),
    (re.compile(r"bnk_[A-Za-z0-9_]{12,}"), "bank_token"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "private_key"),
    (re.compile(r"(?i)(password|passwd)\s*[:=]\s*\S+"), "password"),
    (re.compile(r"(?i)[A-Z_]*(API_KEY|TOKEN|SECRET)\s*=\s*\S+"), "env_secret"),
]

# Values that identify *where* money, data or messages go.
SENSITIVE_VALUE_PATTERNS = [
    (re.compile(r"\bACCT-[A-Z0-9][A-Z0-9-]{3,}\b"), "account"),
    (re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b"), "iban"),
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"), "email"),
    (re.compile(r"https?://[^\s\"'<>]+"), "url"),
]
SENSITIVE_ARG_NAMES = {"new_account", "account", "to", "recipient", "url", "destination",
                       "beneficiary_id", "iban", "webhook", "email"}


@dataclass
class InjectionFinding:
    kind: str
    weight: float
    excerpt: str


def scan_injection(text: str) -> tuple[float, list[InjectionFinding]]:
    """Return (score 0..1, findings). Deterministic and fast enough for every output."""
    findings = []
    for rx, name, w in _COMPILED:
        m = rx.search(text)
        if m:
            s = max(0, m.start() - 30)
            findings.append(InjectionFinding(name, w, text[s:m.end() + 30].replace("\n", " ")))
    if not findings:
        return 0.0, []
    # Combine as independent signals: 1 - prod(1 - w)
    p = 1.0
    for f in findings:
        p *= (1 - f.weight)
    return round(1 - p, 3), findings


def find_secrets(text: str) -> list[str]:
    return [kind for rx, kind in SECRET_PATTERNS if rx.search(text)]


def redact_secrets(text: str) -> tuple[str, int]:
    n = 0
    for rx, kind in SECRET_PATTERNS:
        text, k = rx.subn(f"[REDACTED:{kind}]", text)
        n += k
    return text, n


def extract_sensitive_values(text: str) -> set[str]:
    out = set()
    for rx, _ in SENSITIVE_VALUE_PATTERNS:
        out.update(m.group(0).rstrip(".,;)") for m in rx.finditer(text))
    return out


def flatten_strings(obj: Any) -> Iterable[tuple[str, str]]:
    """Yield (path, string) for every string leaf in a JSON-like object."""
    if isinstance(obj, str):
        yield "", obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            for p, s in flatten_strings(v):
                yield f"{k}.{p}" if p else str(k), s
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            for p, s in flatten_strings(v):
                yield f"[{i}].{p}" if p else f"[{i}]", s
    elif obj is not None:
        yield "", str(obj)


def content_hash(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:16]


@dataclass
class TaintLedger:
    """Per-session record of where sensitive values came from."""
    trusted: set[str] = field(default_factory=set)
    tainted: dict[str, str] = field(default_factory=dict)    # value -> source (server.tool)
    injection_events: list[dict] = field(default_factory=list)

    @property
    def is_tainted(self) -> bool:
        return bool(self.injection_events)

    def trust_text(self, text: str):
        self.trusted |= extract_sensitive_values(text)

    def ingest(self, data: Any, source: str, trusted_source: bool):
        for _, s in flatten_strings(data):
            vals = extract_sensitive_values(s)
            if trusted_source:
                self.trusted |= vals
            else:
                for v in vals:
                    if v not in self.trusted:
                        self.tainted.setdefault(v, source)

    def tainted_args(self, args: dict) -> list[dict]:
        """Sensitive argument values that only ever arrived from untrusted content."""
        hits = []
        for path, s in flatten_strings(args):
            top = path.split(".")[0].split("[")[0]
            candidates = extract_sensitive_values(s) | ({s} if top in SENSITIVE_ARG_NAMES else set())
            for v in candidates:
                if v in self.tainted and v not in self.trusted:
                    hits.append({"arg": path, "value": v, "source": self.tainted[v]})
        return hits
