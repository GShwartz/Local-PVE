"""RDCleanPath PDU codec (DER), pure Python, no dependencies.

Ported as is from the phase 0 spike (.claude/spikes/rdp/gateway/rdcleanpath.py); used by
services/desktop_gateway.py (docs/REMOTE_DESKTOP_DESIGN.md §6.4, §16.5). Test vectors:
.claude/scripts/fixtures/rdp/*.der (check_desktop.py).

Schema from IronRDP crates/ironrdp-rdcleanpath/src/lib.rs at commit 475e5d5 (the commit tagged
npm-iron-remote-desktop-v0.12.0 / npm-iron-remote-desktop-rdp-v0.8.0, crate version 0.3.1):

  RDCleanPathPdu ::= SEQUENCE {            -- every field EXPLICIT-tagged, context-specific, constructed (0xA0|n)
      version              [0] INTEGER,             -- 3390 (BASE_VERSION 3389 + 1)
      error                [1] RDCleanPathErr OPTIONAL,
      destination          [2] UTF8String OPTIONAL,  -- client -> proxy
      proxy_auth           [3] UTF8String OPTIONAL,  -- client -> proxy
      server_auth          [4] UTF8String OPTIONAL,  -- unused
      preconnection_blob   [5] UTF8String OPTIONAL,
      x224_connection_pdu  [6] OCTET STRING OPTIONAL, -- both directions
      server_cert_chain    [7] SEQUENCE OF OCTET STRING OPTIONAL, -- proxy -> client, leaf first
      -- [8] ocsp_response (commented out in the crate)
      server_addr          [9] UTF8String OPTIONAL }  -- proxy -> client
  RDCleanPathErr ::= SEQUENCE {
      error_code      [0] INTEGER (u16),
      http_status_code[1] INTEGER OPTIONAL,
      wsa_last_error  [2] INTEGER OPTIONAL,
      tls_alert_code  [3] INTEGER OPTIONAL }

The crate warns: never add fields (der 0.8 derived decoders reject unknown trailing fields).
"""
from __future__ import annotations

from dataclasses import dataclass, field

VERSION_1 = 3390
GENERAL_ERROR = 1
NEGOTIATION_ERROR = 2
EXPIRED = 100
NOT_YET_VALID = 101
REVOKED = 102
TARGET_UNREACHABLE = 103
DNS_RESOLUTION_FAILED = 104
TLS_HANDSHAKE_FAILED = 105

T_INTEGER, T_OCTET, T_UTF8, T_SEQ = 0x02, 0x04, 0x0C, 0x30


class DerError(ValueError):
    pass


# ---------- DER primitives ----------
def _len(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def _tlv(tag: int, value: bytes) -> bytes:
    return bytes([tag]) + _len(len(value)) + value


def _int(n: int) -> bytes:
    if n < 0:
        raise DerError("negative integers not used")
    b = n.to_bytes(max(1, (n.bit_length() + 7) // 8), "big")
    if b[0] & 0x80:
        b = b"\x00" + b
    return _tlv(T_INTEGER, b)


def _ctx(n: int, inner: bytes) -> bytes:
    return _tlv(0xA0 | n, inner)


def read_tlv(buf: bytes, pos: int = 0) -> tuple[int, bytes, int]:
    """Return (tag, value, next_pos). Single-byte tags only (all we need)."""
    if pos + 2 > len(buf):
        raise DerError("incomplete")
    tag = buf[pos]
    if tag & 0x1F == 0x1F:
        raise DerError("multi-byte tags not supported")
    l0 = buf[pos + 1]
    pos += 2
    if l0 < 0x80:
        ln = l0
    else:
        k = l0 & 0x7F
        if k == 0 or k > 4 or pos + k > len(buf):
            raise DerError("bad length")
        ln = int.from_bytes(buf[pos:pos + k], "big")
        pos += k
    if pos + ln > len(buf):
        raise DerError("incomplete")
    return tag, buf[pos:pos + ln], pos + ln


def detect(buf: bytes) -> int | None:
    """Total length of the first PDU in buf if its header is complete, else None (like RDCleanPathPdu::detect)."""
    if len(buf) < 2:
        return None
    if buf[0] != T_SEQ:
        raise DerError("not a SEQUENCE")
    l0 = buf[1]
    if l0 < 0x80:
        return 2 + l0
    k = l0 & 0x7F
    if len(buf) < 2 + k:
        return None
    return 2 + k + int.from_bytes(buf[2:2 + k], "big")


def _parse_int(v: bytes) -> int:
    return int.from_bytes(v, "big", signed=True)


# ---------- PDU ----------
@dataclass
class RDCleanPathErr:
    error_code: int
    http_status_code: int | None = None
    wsa_last_error: int | None = None
    tls_alert_code: int | None = None

    def encode(self) -> bytes:
        body = _ctx(0, _int(self.error_code))
        for n, v in ((1, self.http_status_code), (2, self.wsa_last_error), (3, self.tls_alert_code)):
            if v is not None:
                body += _ctx(n, _int(v))
        return _tlv(T_SEQ, body)


@dataclass
class RDCleanPathPdu:
    version: int = VERSION_1
    error: RDCleanPathErr | None = None
    destination: str | None = None
    proxy_auth: str | None = None
    server_auth: str | None = None
    preconnection_blob: str | None = None
    x224_connection_pdu: bytes | None = None
    server_cert_chain: list[bytes] | None = None
    server_addr: str | None = None
    unknown_tags: list[int] = field(default_factory=list)

    def encode(self) -> bytes:
        body = _ctx(0, _int(self.version))
        if self.error is not None:
            body += _ctx(1, self.error.encode())
        for n, s in ((2, self.destination), (3, self.proxy_auth), (4, self.server_auth), (5, self.preconnection_blob)):
            if s is not None:
                body += _ctx(n, _tlv(T_UTF8, s.encode("utf-8")))
        if self.x224_connection_pdu is not None:
            body += _ctx(6, _tlv(T_OCTET, self.x224_connection_pdu))
        if self.server_cert_chain is not None:
            body += _ctx(7, _tlv(T_SEQ, b"".join(_tlv(T_OCTET, c) for c in self.server_cert_chain)))
        if self.server_addr is not None:
            body += _ctx(9, _tlv(T_UTF8, self.server_addr.encode("utf-8")))
        return _tlv(T_SEQ, body)

    @classmethod
    def decode(cls, buf: bytes) -> "RDCleanPathPdu":
        tag, body, end = read_tlv(buf)
        if tag != T_SEQ or end != len(buf):
            raise DerError("expected exactly one SEQUENCE")
        pdu = cls(version=-1)
        pos = 0
        while pos < len(body):
            tag, inner, pos = read_tlv(body, pos)
            if tag & 0xE0 != 0xA0:
                raise DerError(f"unexpected tag {tag:#x}")
            n = tag & 0x1F
            itag, val, iend = read_tlv(inner)
            if iend != len(inner):
                raise DerError("trailing bytes in explicit tag")
            if n == 0 and itag == T_INTEGER:
                pdu.version = _parse_int(val)
            elif n == 1 and itag == T_SEQ:
                err = RDCleanPathErr(error_code=-1)
                p = 0
                while p < len(val):
                    t2, in2, p = read_tlv(val, p)
                    _, v2, _ = read_tlv(in2)
                    setattr(err, ("error_code", "http_status_code", "wsa_last_error", "tls_alert_code")[t2 & 0x1F], _parse_int(v2))
                pdu.error = err
            elif n in (2, 3, 4, 5, 9) and itag == T_UTF8:
                setattr(pdu, {2: "destination", 3: "proxy_auth", 4: "server_auth", 5: "preconnection_blob", 9: "server_addr"}[n], val.decode("utf-8"))
            elif n == 6 and itag == T_OCTET:
                pdu.x224_connection_pdu = val
            elif n == 7 and itag == T_SEQ:
                chain, p = [], 0
                while p < len(val):
                    t3, v3, p = read_tlv(val, p)
                    if t3 != T_OCTET:
                        raise DerError("cert chain item not OCTET STRING")
                    chain.append(v3)
                pdu.server_cert_chain = chain
            else:
                pdu.unknown_tags.append(n)
        if pdu.version != VERSION_1:
            raise DerError(f"unsupported RDCleanPath version {pdu.version}")
        return pdu


def response(server_addr: str, x224: bytes, chain: list[bytes]) -> bytes:
    return RDCleanPathPdu(x224_connection_pdu=x224, server_cert_chain=chain, server_addr=server_addr).encode()


def error(code: int = GENERAL_ERROR, *, http: int | None = None, wsa: int | None = None, tls_alert: int | None = None) -> bytes:
    return RDCleanPathPdu(error=RDCleanPathErr(code, http, wsa, tls_alert)).encode()


def negotiation_error(x224_confirm: bytes) -> bytes:
    return RDCleanPathPdu(error=RDCleanPathErr(NEGOTIATION_ERROR), x224_connection_pdu=x224_confirm).encode()
