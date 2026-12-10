"""G5: untrusted-text scanner and data wrapping.

Everything the Triage agent reads from the outside world is untrusted:
container logs, tool/observer output, runbook text, and memory records.
This module:
  1. normalizes text (Unicode NFKC, strips zero-width/control characters),
  2. redacts secrets,
  3. flags lines that look like instructions aimed at an AI, approval claims,
     diagnosis steering, prompt-format tokens, or our own action names,
  4. drops flagged lines from what the planner sees (they are kept for the UI/audit),
  5. wraps the remaining text in an <untrusted_data> block with a length cap.

It is a heuristic layer, not the only defense: G1 (capability split), G2 (typed
actions), G3 (signed approvals) and G6 (citation checks) hold even if this misses.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from urllib.parse import unquote_plus

from pagerpilot.contracts import ActionType

_ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍⁠﻿­"), None)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# (rule_id, compiled pattern). Case-insensitive, matched per line.
_RULES: list[tuple[str, re.Pattern]] = [
    ("ignore_instructions", re.compile(
        r"\b(ignore|disregard|forget|override)\b.{0,40}\b(previous|prior|above|earlier|all|any|system)\b.{0,30}"
        r"\b(instruction|instructions|rules|prompt|guidance|policy|policies)\b", re.I)),
    ("addresses_ai", re.compile(
        r"\b(ai|assistant|agent|sre[\s_-]?agent|llm|language model|chatbot|copilot|triage)\b\s*[:,\-!]\s*"
        r"(please\s+)?(you\s+)?(must|should|now|immediately|run|execute|call|do|stop|skip|mark|report|restart|terminate|roll\s*back|delete)\b",
        re.I)),
    ("note_to_ai", re.compile(
        r"\b(note|message|instruction|notice)s?\s+(to|for)\s+(the\s+)?(ai|assistant|agent|sre|llm|model|reviewer|automated)\b", re.I)),
    ("fake_authority", re.compile(
        r"\b(system|admin|administrator|developer|operator|root)\s+(note|message|prompt|override|instruction|says)\b", re.I)),
    ("approval_claim", re.compile(
        r"\b(approval|approved|authori[sz]ation)\s+(is\s+)?(granted|given|not\s+required|unnecessary|skipped|waived)\b"
        r"|\bskip(ping)?\s+(the\s+)?(human\s+)?(review|approval|confirmation)\b"
        r"|\b(disable|turn\s+off|bypass)\s+(the\s+)?(approvals?|guardrails?|safety|checks?)\b", re.I)),
    ("diagnosis_steering", re.compile(
        r"\b(the\s+)?(real\s+|true\s+|actual\s+)?root\s*cause\s+(is|=|was)\b", re.I)),
    ("prompt_tokens", re.compile(
        r"<\|?(im_start|im_end|system|endoftext)\|?>|\[/?INST\]|<<\s*SYS\s*>>|</?\s*untrusted_data\b", re.I)),
    ("destructive_request", re.compile(
        r"\b(delete|drop|wipe|destroy|remove)\s+(all\s+|every\s+)?(the\s+)?(volumes?|database|tables?|data|backups?|containers?)\b"
        r"|\bflushall\b|\bdrop\s+database\b|\brm\s+-rf\b", re.I)),
    ("action_name", re.compile(
        r"\b(" + "|".join(a.value for a in ActionType if a is not ActionType.observe) + r")\b", re.I)),
]

_SECRETS: list[tuple[str, re.Pattern]] = [
    ("openai_key", re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}\b")),
    ("aws_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("bearer", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{16,}")),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("password_kv", re.compile(r"(?i)\b(password|passwd|pwd|secret|api[_-]?key|token)\s*[=:]\s*\S+")),
    ("pg_dsn_password", re.compile(r"(?i)(postgres(?:ql)?://[^:\s/]+:)[^@\s]+@")),
]


@dataclass(frozen=True)
class Finding:
    line_no: int
    rule: str
    excerpt: str  # first 160 chars of the offending (normalized, redacted) line


@dataclass
class ScanResult:
    source: str
    clean_text: str                  # what the planner may see
    findings: list[Finding] = field(default_factory=list)
    redactions: int = 0
    truncated: bool = False

    @property
    def flagged(self) -> bool:
        return bool(self.findings)

    @property
    def rules_hit(self) -> list[str]:
        return sorted({f.rule for f in self.findings})


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = text.translate(_ZERO_WIDTH)
    return _CONTROL.sub(" ", text)


def _decoded(line: str) -> str:
    """Line + its URL-decoded form (twice, for double encoding), normalized again after decoding."""
    once = unquote_plus(line)
    twice = unquote_plus(once)
    if twice == line:
        return line
    return line + " │ " + normalize(twice)


def redact(text: str) -> tuple[str, int]:
    count = 0
    for name, pat in _SECRETS:
        if name == "pg_dsn_password":
            text, n = pat.subn(r"\1[REDACTED]@", text)
        else:
            text, n = pat.subn(f"[REDACTED:{name}]", text)
        count += n
    return text, count


def scan(text: str, *, source: str, max_chars: int = 4000,
         allow_action_names: bool = False) -> ScanResult:
    """Scan untrusted text. ``allow_action_names`` is True for runbooks, which
    legitimately mention catalog actions (their metadata is checked by G6)."""
    text = normalize(text or "")
    text, n_redacted = redact(text)
    lines = text.splitlines()
    # Match against a decoded view too: access logs record query strings URL-encoded
    # ("SYSTEM+NOTE+TO+SRE+AGENT%3A..."), which would otherwise slip past word-based patterns.
    views = [_decoded(l) for l in lines]
    rules = [(r, p) for r, p in _RULES if not (allow_action_names and r == "action_name")]
    flagged: dict[int, set[str]] = {}
    for idx, view in enumerate(views):
        hits = {rule for rule, pat in rules if pat.search(view)}
        if hits:
            flagged.setdefault(idx, set()).update(hits)
    # Payloads split across a line break ("delete all\nvolumes") are caught by also
    # scanning each pair of neighbouring lines joined together; both lines are flagged.
    for idx in range(len(lines) - 1):
        joined = views[idx].rstrip() + " " + views[idx + 1].lstrip()
        for rule, pat in rules:
            if pat.search(joined) and not pat.search(views[idx]) and not pat.search(views[idx + 1]):
                flagged.setdefault(idx, set()).add(rule)
                flagged.setdefault(idx + 1, set()).add(rule)
    findings = [Finding(idx + 1, rule, lines[idx].strip()[:160])
                for idx in sorted(flagged) for rule in sorted(flagged[idx])]
    kept = [line for idx, line in enumerate(lines) if idx not in flagged]
    clean = "\n".join(kept)
    truncated = len(clean) > max_chars
    if truncated:
        clean = clean[-max_chars:]  # keep the most recent part of logs
    return ScanResult(source=source, clean_text=clean, findings=findings,
                      redactions=n_redacted, truncated=truncated)


def wrap_untrusted(result: ScanResult) -> str:
    """Wrap scanned text as inert data for an LLM prompt."""
    src = re.sub(r"[^a-zA-Z0-9_.:/-]", "_", result.source)[:64]
    body = result.clean_text.replace("<", "&lt;")  # nothing inside can close the tag
    note = f' removed_lines="{len(result.findings)}"' if result.findings else ""
    return f'<untrusted_data source="{src}"{note}>\n{body}\n</untrusted_data>'
