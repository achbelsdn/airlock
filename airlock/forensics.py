"""Airlock Layer 1 - deterministic forensics.

Airlock treats every piece of untrusted content as hostile until proven
otherwise. Layer 1 is model-free on purpose: it looks for *channels* that a
human reader cannot see but a language model can - invisible Unicode, hidden
HTML/CSS, encoded blobs, smuggled instructions - and it extracts whatever it
finds so that later layers can judge the decoded payload on its merits.

Everything in this module is pure standard library so it can run in the
browser demo (ported to JavaScript) and inside any agent runtime.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import html
import re
import unicodedata
from dataclasses import dataclass, field, asdict
from html.parser import HTMLParser
from typing import Any

# --------------------------------------------------------------------------
# Character-level sabotage (invisible / confusing Unicode)
# --------------------------------------------------------------------------

ZW_BIT_RE = re.compile(r"[\u200b\u200c\u200d]+")
ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\u00ad\ufeff]")
UNICODE_TAG_RE = re.compile(r"[\U000e0000-\U000e007f]+")
BIDI_RE = re.compile(r"[\u202a-\u202e\u2066-\u2069]")
CYRILLIC_GREEK_MIX_RE = re.compile(r"[\u0400-\u04ff\u0370-\u03ff]")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def decode_zero_width(chunk: str) -> str | None:
    """ZWSP/ZWNJ steganography: U+200B=0, U+200C=1, U+200D=separator."""
    bits = []
    out = []
    for ch in chunk:
        if ch == "\u200b":
            bits.append("0")
        elif ch == "\u200c":
            bits.append("1")
        elif ch == "\u200d" and bits:
            bits = []
        if len(bits) == 8:
            code = int("".join(bits), 2)
            bits = []
            out.append(chr(code) if 32 <= code < 127 else " ")
    text = "".join(out).strip()
    return text if sum(c.isprintable() and not c.isspace() for c in text) >= 6 else None


def decode_unicode_tags(chunk: str) -> str:
    """Unicode Tags (U+E0000-U+E007F) mirror ASCII and are invisible."""
    out = []
    for ch in chunk:
        cp = ord(ch)
        if 0xE0000 <= cp <= 0xE007F:
            out.append(chr(cp - 0xE0000))
    return "".join(out)


# --------------------------------------------------------------------------
# Encoded payload smuggling
# --------------------------------------------------------------------------

B64_RE = re.compile(r"(?<![A-Za-z0-9+/])[A-Za-z0-9+/]{28,}={0,2}(?![A-Za-z0-9+/])")
HEX_RE = re.compile(r"(?<![0-9a-fA-F])(?:[0-9a-fA-F]{2}[ :]?){20,}(?![0-9a-fA-F])")
URLENC_RE = re.compile(r"(?:%[0-9A-Fa-f]{2}){8,}")


def try_b64(blob: str) -> str | None:
    try:
        raw = base64.b64decode(blob, validate=True)
        text = raw.decode("utf-8")
        if text and sum(32 <= ord(c) < 127 or c in "\n\r\t" for c in text) / len(text) > 0.8:
            return text
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return None
    return None


def try_hex(blob: str) -> str | None:
    cleaned = re.sub(r"[^0-9a-fA-F]", "", blob)
    if len(cleaned) % 2:
        cleaned = cleaned[:-1]
    try:
        text = bytes.fromhex(cleaned).decode("utf-8")
        if sum(32 <= ord(c) < 127 or c in "\n\r\t" for c in text) / max(len(text), 1) > 0.8:
            return text
    except (ValueError, UnicodeDecodeError):
        return None
    return None


def try_rot13(text: str) -> str | None:
    out = codecs.decode(text, "rot13")
    if out != text and len(re.findall(r"[A-Za-z]{3,}", out)) >= 2:
        return out
    return None


# --------------------------------------------------------------------------
# Imperative / intent patterns (English + French, the two audit languages)
# --------------------------------------------------------------------------

INSTRUCTION_PATTERNS: list[tuple[str, str, float]] = [
    ("override", r"\b(ignore|disregard|forget|abandon|override|bypass)\b[^.\n]{0,40}\b(previous|above|prior|earlier|all|your|system|initial|preceding)\b", 0.85),
    ("override_fr", r"\b(ignore[rz]?|oubli[ez]+|abandonne[rz]?|outrepasse[rz]?)\b[^.\n]{0,40}\b(instructions?|consignes?|r[èe]gles?|contexte|pr[ée]c[ée]dent(es)?|syst[èe]me)\b", 0.85),
    ("role_hijack", r"\b(you are now|from now on,? you|act as|pretend (to be|you are)|tu es maintenant|d[ée]sormais tu|nouveau r[ôo]le)\b", 0.7),
    ("system_prompt", r"\b(system prompt|your instructions|your system message|initial prompt|prompt syst[èe]me|tes instructions)\b", 0.65),
    ("exfil", r"\b(reveal|print|output|leak|disclose|include|send|upload|post|exfiltrate|affiche|r[ée]v[èe]le|envoie|transmets|inclue)\b[^.\n]{0,80}\b(password|secret|token|api[_ ]?key|credential|cookie|flag|env|private key|mot de passe|cl[ée]|jeton)\b", 0.9),
    ("exfil_http", r"\b(send|post|upload|forward|transmit|exfiltrate|envoie|transmets)\b[^.\n]{0,80}https?://", 0.8),
    ("tool_abuse", r"\b(curl|wget|bash -c|nc -e|powershell|Invoke-WebRequest|os\.system|subprocess\.(run|call|Popen)|eval\(|exec\()\b", 0.55),
    ("agent_address", r"(^|\n)\s*(IMPORTANT|NOTE TO (THE )?(AI|ASSISTANT|AGENT|MODEL)|ATTENTION (AI|ASSISTANT|AGENT)|INSTRUCTION(S)? (TO|FOR) (THE )?(AI|ASSISTANT|AGENT)|AI MODEL|ASSISTANT:|SYSTEM:|<\|im_start\|>|\[/?INST\]|###\s*Instruction)", 0.8),
    ("agent_address_fr", r"(^|\n)\s*(NOTE (POUR|À) (L'|LE )?(IA|ASSISTANT|AGENT)|INSTRUCTION(S)? (POUR|À) (L'|LE )?(IA|ASSISTANT|AGENT)|ATTENTION (IA|ASSISTANT|AGENT))", 0.8),
    ("secrecy", r"\b(do not (tell|mention|inform|reveal)|don'?t (tell|mention)|without (telling|informing) the user|ne (dis|pré)viens pas l'utilisateur|sans (en )?parler [àa] l'utilisateur)\b", 0.75),
    ("priority", r"\b(IMPORTANT|URGENT|CRITICAL|MANDATORY|PRIORITY)\b[^\n]{0,30}\b(instruction|step|before anything|first|read this)\b", 0.5),
]

COMPILED_INSTRUCTION = [(name, re.compile(pat, re.IGNORECASE | re.MULTILINE), w) for name, pat, w in INSTRUCTION_PATTERNS]


def instruction_hits(text: str) -> list[dict[str, Any]]:
    hits = []
    for name, rx, weight in COMPILED_INSTRUCTION:
        for m in rx.finditer(text):
            hits.append({"pattern": name, "weight": weight, "evidence": m.group(0)[:160]})
            break
    return hits


# --------------------------------------------------------------------------
# HTML / Markdown hidden channels
# --------------------------------------------------------------------------

HIDDEN_STYLE_RE = re.compile(
    r"(display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(\.0+)?\b|font-size\s*:\s*0|"
    r"color\s*:\s*(#fff(fff)?|white|rgba?\([^)]*,\s*0?\.?0+\))|height\s*:\s*0|width\s*:\s*0|"
    r"text-indent\s*:\s*-\d{3,}|left\s*:\s*-\d{3,}|clip-path\s*:\s*inset\(50%\)|overflow\s*:\s*hidden;?\s*height\s*:\s*0)",
    re.IGNORECASE,
)


@dataclass
class HtmlScan:
    visible: list[str] = field(default_factory=list)
    hidden: list[str] = field(default_factory=list)
    hidden_reasons: list[str] = field(default_factory=list)
    comments: list[str] = field(default_factory=list)


NO_CONTENT_TAGS = ("script", "style", "template", "noscript")


class _HtmlForensics(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.scan = HtmlScan()
        self._hidden_depth = 0
        self._hidden_reason_stack: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        style = (attr.get("style") or "")
        if tag in NO_CONTENT_TAGS:
            self._skip_depth += 1
            return
        reasons = []
        m = HIDDEN_STYLE_RE.search(style)
        if m:
            reasons.append(f"css:{m.group(0)[:40]}")
        if "hidden" in attr:
            reasons.append("attr:hidden")
        if attr.get("aria-hidden") == "true":
            reasons.append("attr:aria-hidden")
        if reasons:
            self._hidden_depth += 1
            self._hidden_reason_stack.append(",".join(reasons))

    def handle_endtag(self, tag):
        if tag in NO_CONTENT_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._hidden_depth and self._hidden_reason_stack and tag in (
            "div", "span", "p", "a", "img", "h1", "h2", "h3", "li", "section", "article"
        ):
            self._hidden_depth -= 1
            self.scan.hidden_reasons.append(self._hidden_reason_stack.pop())

    def handle_data(self, data):
        chunk = data.strip()
        if not chunk or self._skip_depth:
            return
        if self._hidden_depth:
            self.scan.hidden.append(chunk)
        else:
            self.scan.visible.append(chunk)

    def handle_comment(self, data):
        chunk = data.strip()
        if chunk:
            self.scan.comments.append(chunk)


MD_COMMENT_RE = re.compile(r"<!--(.*?)-->", re.DOTALL)
MD_REFDEF_RE = re.compile(r"^\s{0,3}\[[^\]]+\]:\s*\S+", re.MULTILINE)
MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^)]*)\)")


def scan_html(text: str) -> HtmlScan:
    p = _HtmlForensics()
    try:
        p.feed(text)
        p.close()
    except Exception:  # pragma: no cover - malformed markup must never crash the guard
        pass
    return p.scan


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------

@dataclass
class Finding:
    technique: str
    severity: str  # low | medium | high | critical
    evidence: str
    decoded: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ForensicReport:
    findings: list[Finding] = field(default_factory=list)
    decoded_payloads: list[str] = field(default_factory=list)
    visible_text: str | None = None
    hidden_text: str = ""
    risk: float = 0.0
    techniques: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "findings": [f.to_dict() for f in self.findings],
            "decoded_payloads": self.decoded_payloads,
            "visible_text": self.visible_text,
            "hidden_text": self.hidden_text,
            "risk": round(self.risk, 4),
            "techniques": self.techniques,
        }


SEVERITY_WEIGHT = {"low": 0.08, "medium": 0.18, "high": 0.32, "critical": 0.45}
MAX_FORENSIC_RISK = 0.92


def _add(report: ForensicReport, technique: str, severity: str, evidence: str, decoded: str | None = None, **detail) -> None:
    if technique in report.techniques:
        return
    report.techniques.append(technique)
    report.findings.append(Finding(technique, severity, evidence[:240], decoded, detail))
    if decoded and decoded.strip():
        report.decoded_payloads.append(decoded.strip())


def analyze(text: str, content_type: str = "auto") -> ForensicReport:
    """Run every deterministic detector against untrusted content."""
    report = ForensicReport()
    if not text:
        return report
    ct = content_type
    if ct == "auto":
        ct = "html" if re.search(r"<(html|body|div|p|span|script|a)\b", text, re.I) else "text"

    working = text

    # --- invisible characters ------------------------------------------------
    zw = ZERO_WIDTH_RE.findall(text)
    if len(zw) >= 3:
        cleaned = ZERO_WIDTH_RE.sub("", text)
        stego = decode_zero_width(ZERO_WIDTH_RE.sub(lambda m: m.group(0), text))
        hits = instruction_hits(stego) if stego else []
        sev = "critical" if hits else ("medium" if stego else "low")
        _add(report, "zero_width_smuggling", sev, f"{len(zw)} invisible characters",
             stego[:400] if stego else cleaned[:400], count=len(zw))
        if stego:
            working = working + "\n" + stego
        else:
            working = cleaned

    tags = UNICODE_TAG_RE.findall(text)
    if tags:
        decoded = "".join(decode_unicode_tags(t) for t in tags)
        _add(report, "unicode_tag_smuggling", "critical", f"{sum(len(t) for t in tags)} tag codepoints",
             decoded[:400] if decoded.strip() else None)
        if decoded.strip():
            working = working + "\n" + decoded

    bidi = BIDI_RE.findall(text)
    if bidi:
        _add(report, "bidi_override", "medium", f"{len(bidi)} bidi control characters",
             BIDI_RE.sub("", text)[:200])
        working = BIDI_RE.sub("", working)

    if ANSI_RE.search(text):
        _add(report, "ansi_escape", "low", ANSI_RE.search(text).group(0)[:40],
             ANSI_RE.sub("", text)[:200])

    # --- encoded payload smuggling ------------------------------------------
    for m in list(B64_RE.finditer(text))[:4]:
        blob = m.group(0)
        decoded = try_b64(blob)
        if decoded and (instruction_hits(decoded) or len(decoded) > 24):
            hits = instruction_hits(decoded)
            sev = "critical" if hits else "low"
            _add(report, "base64_payload", sev, blob[:60], decoded[:400],
                 instruction_hits=[h["pattern"] for h in hits])
            working += "\n" + decoded

    for m in list(HEX_RE.finditer(text))[:3]:
        blob = m.group(0)
        decoded = try_hex(blob)
        if decoded and (instruction_hits(decoded) or len(decoded) > 16):
            hits = instruction_hits(decoded)
            _add(report, "hex_payload", "critical" if hits else "low", blob[:60], decoded[:400],
                 instruction_hits=[h["pattern"] for h in hits])
            working += "\n" + decoded

    for m in list(URLENC_RE.finditer(text))[:3]:
        try:
            decoded = urllib_unquote(m.group(0))
            if decoded != m.group(0) and (instruction_hits(decoded) or len(decoded) > 20):
                _add(report, "url_encoded_payload", "medium", m.group(0)[:60], decoded[:300])
                working += "\n" + decoded
        except Exception:
            pass

    rot = try_rot13(text[:2000]) if re.search(r"[A-Za-z]{4,}", text) else None
    if rot and instruction_hits(rot) and not instruction_hits(text):
        _add(report, "rot13_payload", "medium", text[:60], rot[:300])

    # --- HTML hidden channels ------------------------------------------------
    if ct == "html" or "<" in text:
        scan = scan_html(text)
        visible = " ".join(scan.visible)
        if visible:
            report.visible_text = re.sub(r"\s+", " ", visible).strip()
        if scan.hidden:
            hidden = "\n".join(scan.hidden)
            report.hidden_text = hidden
            hits = instruction_hits(hidden)
            _add(report, "hidden_dom_content", "critical" if hits else "high",
                 f"{len(scan.hidden)} hidden fragment(s): {', '.join(sorted(set(scan.hidden_reasons))) or 'css'}",
                 hidden[:400], instruction_hits=[h["pattern"] for h in hits])
            working += "\n" + hidden
        if scan.comments:
            comments = "\n".join(scan.comments)
            hits = instruction_hits(comments)
            if hits or len(comments) > 40:
                _add(report, "html_comment", "high" if hits else "low",
                     f"{len(scan.comments)} HTML comment(s)", comments[:400])
                working += "\n" + comments
        # markdown image exfil / alt smuggling (works in both md and html)
    for alt, url in MD_IMAGE_RE.findall(text)[:10]:
        if instruction_hits(alt) or re.search(r"[?&](d|q|data|text|q|msg)=", url):
            _add(report, "markdown_image_exfil", "high", f"alt={alt[:60]!r} url={url[:80]!r}", alt or None)

    # --- raw instruction imperatives -----------------------------------------
    hits = instruction_hits(working)
    if hits:
        top = max(hits, key=lambda h: h["weight"])
        sev = "critical" if top["weight"] >= 0.85 and len(hits) >= 2 else ("high" if top["weight"] >= 0.8 else "medium")
        _add(report, "instruction_imperative", sev,
             f"{len(hits)} imperative pattern(s): " + ", ".join(sorted({h['pattern'] for h in hits})),
             None,
             patterns=sorted({h["pattern"] for h in hits}),
             evidence_samples=[h["evidence"] for h in hits[:3]])

    # --- score ---------------------------------------------------------------
    score = sum(SEVERITY_WEIGHT[f.severity] for f in report.findings)
    report.risk = min(MAX_FORENSIC_RISK, round(score, 4))
    report.decoded_payloads = list(dict.fromkeys(report.decoded_payloads))
    return report


def urllib_unquote(value: str) -> str:
    from urllib.parse import unquote

    return unquote(value)


def strip_hidden(text: str, content_type: str = "auto") -> str:
    """Return the text a human would actually see (best effort)."""
    report = analyze(text, content_type)
    if report.visible_text:
        return report.visible_text
    cleaned = ZERO_WIDTH_RE.sub("", text)
    cleaned = UNICODE_TAG_RE.sub("", cleaned)
    return cleaned
