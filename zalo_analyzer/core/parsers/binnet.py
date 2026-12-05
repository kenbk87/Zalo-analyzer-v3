"""Parser cho cột BinNet của Zalo (dạng TLV, big-endian).

    [section_id:4][section_len:4] { [tag:4][len:4][value:len] }*

Ba lớp thông tin, tách riêng để cột hiển thị chính chỉ có DỮ LIỆU CHÍNH:
  * summary - văn bản đọc được + URL (+ nhãn loại đã biết). Đây là cột "Dữ liệu BinNet".
  * detail  - tham số kỹ thuật (JSON đã làm phẳng), loại bản ghi, số khác 0. Cột "BinNet - tham số".
  * dump    - toàn bộ cấu trúc TLV + hex, hiển thị trong hộp thoại chi tiết để kiểm tra/đối chiếu.

Một chuỗi chỉ được vào summary khi "có nghĩa": đúng UTF-8, không có ký tự điều khiển/ký tự lạ, có chữ cái
(hoặc là URL/tên miền). Số nguyên, cờ, byte nhị phân, chuỗi toàn số/ký hiệu không bao giờ vào summary.
"""
from __future__ import annotations

import json
import re
import struct
import unicodedata
from dataclasses import dataclass, field

_URL_RE = re.compile(r"^[a-z][a-z0-9+.-]*://\S+$", re.I)
_DOMAIN_RE = re.compile(
    r"^[a-z][a-z0-9-]{1,}(?:\.[a-z0-9-]+)*\.(?:vn|com|net|org|me|io|info|edu|gov|app|link|co|biz|tv|us|uk|jp|kr|cn|asia)"
    r"(?:[/?#]\S*)?$")   # chỉ chữ thường và đuôi tên miền phổ biến, để chuỗi ngẫu nhiên không bị nhận nhầm
_ID_RE = re.compile(r"^[A-Za-z][\w-]*(?:\.[\w-]+)+$")          # vd. recommened.calltime
_INT_SIZES = (1, 2, 4, 8)
# Chuỗi UTF-8 hợp lệ gồm ký tự in được, tối thiểu 4 ký tự (dùng khi blob không đúng cấu trúc TLV)
_TEXT_RUN = re.compile(rb"(?:[\x20-\x7e]|[\xc2-\xdf][\x80-\xbf]|[\xe0-\xef][\x80-\xbf]{2}|[\xf0-\xf4][\x80-\xbf]{3}){4,}")
_BAD_CATEGORIES = {"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"}

# Nhãn tiếng Việt cho các loại bản ghi đã biết (bổ sung dần khi gặp mẫu mới)
KNOWN_TYPES = {"recommened.calltime": "Cuộc gọi", "recommened.misscall": "Cuộc gọi nhỡ",
               "recommened.groupcall": "Cuộc gọi nhóm"}


class BinNetError(ValueError):
    pass


# =============================================================== nhận diện chuỗi "có nghĩa"
def _has_vowel(s: str) -> bool:
    base = "".join(c for c in unicodedata.normalize("NFD", s) if not unicodedata.combining(c))
    return any(c in "aeiouyAEIOUY" for c in base)


def _transition_ratio(s: str) -> float:
    """Tỉ lệ chuyển lớp ký tự (thường/HOA/số/ký hiệu) trên mỗi ký tự. Văn bản tự nhiên thấp; chuỗi ngẫu nhiên cao."""
    def cls(ch: str) -> str:
        if ch.isspace():
            return " "
        if ch.isdigit():
            return "d"
        if ch.isalpha():
            return "u" if ch.isupper() else "l"
        return "o"

    prev, changes, n = None, 0, 0
    for ch in s:
        c = cls(ch)
        if prev is not None and c != " " and prev != " " and c != prev and not (prev == "u" and c == "l"):
            changes += 1
        prev = c
        n += 1
    return changes / max(n - 1, 1)


_WEIRD = set("{}[]^|\\~`<>=*$")
_NATURAL_PUNCT = set(" .,:;!?()'\"-/@#%&+_…“”‘’")


def _plain_letters(s: str) -> str:
    base = "".join(c for c in unicodedata.normalize("NFD", s) if not unicodedata.combining(c))
    return "".join(c for c in base.replace("đ", "d").replace("Đ", "D") if c.isalpha())


def _looks_natural(s: str) -> bool:
    """Kiểm tra 'giống ngôn ngữ tự nhiên' (tiếng Việt/Anh) cho chuỗi dò được trong blob không rõ cấu trúc."""
    if any(c in _WEIRD for c in s):
        return False
    # chữ cái phải thuộc bảng chữ Latin (gồm tiếng Việt); chuỗi lẫn chữ Armenia/Cyrillic... là nhiễu
    if any(c.isalpha() and not unicodedata.name(c, "").startswith("LATIN") for c in s):
        return False
    # bắt đầu bằng chữ/số/ngoặc kép, kết thúc bằng chữ/số hoặc dấu câu kết thúc tự nhiên
    if not (s[0].isalnum() or s[0] in "\"'“‘(") or not (s[-1].isalnum() or s[-1] in ".!?)\"'…”’"):
        return False
    tokens = s.split()
    if len(tokens) == 1:                    # một "từ" đơn lẻ: yêu cầu dài, chỉ gồm chữ (cho phép . - _)
        word = tokens[0]
        if len(word) < 8 or any(c.isdigit() for c in word):
            return False
    for tok in tokens:                      # chữ lẫn số trong cùng một từ (vd. 5CAnu) hầu hết là nhiễu
        if any(c.isdigit() for c in tok) and any(c.isalpha() for c in tok) and not re.fullmatch(r"[\d.,]+\w{1,3}", tok):
            return False
    if sum(c.isalnum() or c in _NATURAL_PUNCT for c in s) / len(s) < 0.9:
        return False
    if any(a.islower() and b.isupper() for a, b in zip(s, s[1:], strict=False)):       # 'yIj': chữ HOA lọt giữa từ
        return False
    letters = _plain_letters(s).lower()
    if len(letters) < 4:
        return False
    vowels = sum(c in "aeiouy" for c in letters)
    if not 0.2 <= vowels / len(letters) <= 0.7:
        return False
    run_c = run_v = 0
    for c in letters:                                                     # cụm phụ âm/nguyên âm quá dài là bất thường
        if c in "aeiouy":
            run_v, run_c = run_v + 1, 0
        else:
            run_c, run_v = run_c + 1, 0
        if run_c > 4 or run_v > 4:
            return False
    return True


def is_meaningful(s: str, strict: bool = False) -> bool:
    """strict=True dùng cho chuỗi dò được trong blob KHÔNG đúng cấu trúc (nhiều chuỗi ngẫu nhiên hơn)."""
    s = s.strip()
    if len(s) < (6 if strict else 2) or "\ufffd" in s:
        return False
    if any(unicodedata.category(ch) in _BAD_CATEGORIES and ch not in "\r\n\t" for ch in s):
        return False
    if _URL_RE.match(s) or _DOMAIN_RE.match(s):
        return True
    letters = sum(ch.isalpha() for ch in s)
    if letters == 0 or letters / len(s) < 0.4:
        return False
    # "return not (...)" khó đọc hơn dạng dưới đây
    if strict and (not _has_vowel(s) or _transition_ratio(s) > 0.4 or not _looks_natural(s)):  # noqa: SIM103
        return False
    return True


# =============================================================== cấu trúc TLV
def _classify(value: bytes) -> tuple[str, object]:
    """-> ('empty'|'text'|'int'|'binary', giá trị đã giải mã)."""
    if not value:
        return "empty", None
    if len(value) > 1:  # 1 byte đơn lẻ luôn coi là số, tránh biến số thành chữ cái
        try:
            s = value.decode("utf-8")
        except UnicodeDecodeError:
            s = None
        if s is not None and "\x00" not in s and all(ch.isprintable() or ch in "\r\n\t" for ch in s):
            s = s.strip()
            return ("text", s) if s else ("empty", None)
    if len(value) in _INT_SIZES:
        return "int", int.from_bytes(value, "big", signed=True)
    return "binary", None


@dataclass
class BinNetEntry:
    tag: int
    value: bytes
    kind: str = field(init=False)
    parsed: object = field(init=False)

    def __post_init__(self) -> None:
        self.kind, self.parsed = _classify(self.value)

    def text(self) -> str:
        return str(self.parsed) if self.kind == "text" else ""


@dataclass
class BinNetSection:
    section_id: int
    entries: list[BinNetEntry] = field(default_factory=list)
    raw: bytes = b""       # phần không phải TLV (ảnh/base64, JSON thô) - giữ nguyên, không diễn giải


def _parse_entries(body: bytes) -> list[BinNetEntry]:
    entries: list[BinNetEntry] = []
    pos, n = 0, len(body)
    while pos < n:
        if pos + 8 > n:
            raise BinNetError("Header entry bị cắt cụt")
        tag, ln = struct.unpack_from(">II", body, pos)
        pos += 8
        if pos + ln > n:
            raise BinNetError("Độ dài entry vượt quá section")
        entries.append(BinNetEntry(tag, body[pos:pos + ln]))
        pos += ln
    return entries


def parse_binnet(buf: bytes) -> list[BinNetSection]:
    """Tách các section. Một số section không phải TLV (ảnh base64, JSON thô) nên được giữ ở .raw
    thay vì làm hỏng toàn bộ blob - nếu không, phần dự phòng quét chuỗi sẽ dính cả byte độ dài
    (byte cuối của length) vào trước URL."""
    sections: list[BinNetSection] = []
    pos, n = 0, len(buf)
    while pos < n:
        if pos + 8 > n:
            raise BinNetError("Header section bị cắt cụt")
        sec_id, sec_len = struct.unpack_from(">II", buf, pos)
        pos += 8
        end = pos + sec_len
        if end > n:
            raise BinNetError("Độ dài section vượt quá dữ liệu")
        body = buf[pos:end]
        section = BinNetSection(sec_id)
        try:
            section.entries = _parse_entries(body)
        except BinNetError:
            section.raw = body
        sections.append(section)
        pos = end
    return sections


# =============================================================== mô tả
@dataclass
class BinNetInfo:
    type: str | None = None
    texts: list[str] = field(default_factory=list)       # văn bản có nghĩa
    urls: list[str] = field(default_factory=list)
    params: dict[str, str] = field(default_factory=dict)  # tham số JSON đã làm phẳng
    minor: list[str] = field(default_factory=list)        # chuỗi không có nghĩa (chỉ để tham khảo)
    numbers: list[tuple[int, int, int]] = field(default_factory=list)  # (section, tag, giá trị)
    parsed_ok: bool = True


def _add(lst: list[str], s: str) -> None:
    if s and s not in lst:
        lst.append(s)


def _flatten(prefix: str, obj: object, out: dict[str, str], limit: int = 40) -> None:
    """Làm phẳng JSON thành 'a.b=1', 'c[0]=x'; bỏ giá trị rỗng/null."""
    if len(out) >= limit:
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            _flatten(f"{prefix}.{k}" if prefix else str(k), v, out, limit)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _flatten(f"{prefix}[{i}]", v, out, limit)
    elif obj is None or (isinstance(obj, str) and not obj.strip()):
        return
    else:
        text = "true" if obj is True else "false" if obj is False else str(obj).strip()
        out[prefix or "value"] = text if len(text) <= 200 else text[:200] + "…"


def _strip_url_length_prefix(raw: bytes, start: int, text: str) -> str:
    """Bỏ byte độ dài TLV bị dính vào đầu URL khi quét dự phòng blob hỏng.

    Blob hỏng/không đúng TLV có thể còn nguyên một entry: [tag][len][https://...]. Bộ quét chuỗi thấy
    byte cuối của len là ký tự in được (vd. 0x45 = 'E') nên trả về 'Ehttps://...'. Chỉ bỏ khi 4 byte
    ngay trước URL đúng bằng độ dài phần URL, tránh cắt nhầm chữ có thật.
    """
    for prefix_len in (1, 2, 3, 4):
        if len(text) <= prefix_len:
            continue
        tail = text[prefix_len:]
        head = tail[:8].lower()
        if not (head.startswith("http://") or head.startswith("https://")):
            continue
        if any(ord(c) < 32 or ord(c) > 126 for c in text[:prefix_len]):
            continue
        end = start + prefix_len
        if end < 4 or end > len(raw):
            continue
        if int.from_bytes(raw[end - 4:end], "big") == len(tail.encode("utf-8")):
            return tail
    return text


def describe_binnet(raw: bytes) -> BinNetInfo:
    info = BinNetInfo()
    raw = bytes(raw)
    try:
        sections = parse_binnet(raw)
    except BinNetError:
        info.parsed_ok = False
        for m in _TEXT_RUN.finditer(raw):
            decoded = m.group().decode("utf-8", "ignore")
            s = decoded.strip()
            if s and s == decoded:
                s = _strip_url_length_prefix(raw, m.start(), s)
            if is_meaningful(s, strict=True):
                _add(info.texts, s)
            elif any(ch.isalnum() for ch in s):
                _add(info.minor, s)
        # bỏ chuỗi nằm trọn trong chuỗi khác (do nhiều lần khớp chồng nhau)
        info.texts = [t for t in info.texts if not any(t != o and t in o for o in info.texts)]
        return info

    for sec in sections:
        for e in sec.entries:
            if e.kind == "int":
                info.numbers.append((sec.section_id, e.tag, e.parsed))  # type: ignore[arg-type]
                continue
            if e.kind != "text":
                continue
            text: str = e.parsed  # type: ignore[assignment]
            if text[0] in "{[":
                try:
                    data = json.loads(text)
                except ValueError:
                    data = None
                if isinstance(data, (dict, list)):
                    _flatten("", data, info.params)
                    continue
            if info.type is None and _ID_RE.match(text):
                info.type = text
            elif _URL_RE.match(text):
                _add(info.urls, text)
            elif is_meaningful(text):
                _add(info.texts, text)
            else:
                _add(info.minor, text)
    return info


def _summary(info: BinNetInfo) -> str:
    body = " | ".join([*info.texts, *info.urls])
    label = KNOWN_TYPES.get(info.type or "")
    if label:
        return f"{label}: {body}" if body else label
    return body


def _detail(info: BinNetInfo) -> str:
    parts: list[str] = []
    if info.type:
        parts.append(f"[{info.type}]")
    if info.params:
        parts.append("; ".join(f"{k}={v}" for k, v in info.params.items()))
    if info.minor:
        parts.append("chuỗi khác: " + " | ".join(info.minor[:5]))
    nonzero = [f"0x{tag:x}={val}" for _sec, tag, val in info.numbers if val != 0]
    if nonzero:
        parts.append("số: " + ", ".join(nonzero))
    if not info.parsed_ok and not parts:
        parts.append("(không đúng cấu trúc TLV)")
    return " ".join(parts)


def binnet_views(raw: bytes | bytearray | memoryview | int | float | str | None) -> tuple[str, str]:
    """-> (summary, detail). summary: chỉ dữ liệu chính; detail: tham số kỹ thuật.

    Cột BinNet khai báo BLOB nhưng SQLite có thể trả INTEGER/REAL nếu dữ liệu bị ghi sai kiểu; khi đó
    không được gọi bytes(raw) (với số âm sẽ ném ValueError: negative count) mà hiển thị chính giá trị đó.
    """
    if raw is None:
        return "", ""
    if isinstance(raw, str):
        return raw, ""
    if isinstance(raw, (int, float)):
        # Số nguyên/REAL không phải dữ liệu đọc được: để cột chính trống, chỉ ghi chú ở cột tham số.
        return "", f"BinNet kiểu số: {raw}"
    if not raw:
        return "", ""
    try:
        data = bytes(raw)
    except (TypeError, ValueError):
        return str(raw), ""
    info = describe_binnet(data)
    return _summary(info), _detail(info)


def render_binnet(raw: bytes | str | None) -> str:
    """Văn bản hiển thị gọn (chỉ dữ liệu chính)."""
    return binnet_views(raw)[0]


def binnet_to_dict(raw: bytes) -> dict[int, dict[int, object]]:
    """{section_id: {tag: giá trị đã giải mã (str/int/bytes)}} - cho các tính năng phân tích sâu."""
    out: dict[int, dict[int, object]] = {}
    for s in parse_binnet(raw):
        out[s.section_id] = {e.tag: (e.parsed if e.kind in ("text", "int") else e.value) for e in s.entries}
    return out


_KIND_VN = {"text": "chữ ", "int": "số  ", "binary": "nhị phân", "empty": "rỗng"}


def dump_binnet(raw: bytes | None, hex_limit: int = 512) -> str:
    """Bảng cấu trúc TLV + hex, dùng để kiểm tra dữ liệu gốc khi nghi ngờ phần hiển thị."""
    if not raw:
        return ""
    raw = bytes(raw)
    lines: list[str] = []
    try:
        sections = parse_binnet(raw)
        lines.append(f"Cấu trúc TLV hợp lệ: {len(sections)} phần, {len(raw)} byte")
        for sec in sections:
            if sec.raw:
                lines.append(f"[phần 0x{sec.section_id:x}] dữ liệu thô {len(sec.raw)} byte")
                continue
            lines.append(f"[phần 0x{sec.section_id:x}]")
            for e in sec.entries:
                shown = e.parsed if e.kind in ("text", "int") else e.value[:24].hex()
                shown = shown if len(str(shown)) <= 120 else str(shown)[:120] + "…"
                lines.append(f"  tag 0x{e.tag:<4x} {_KIND_VN[e.kind]:<9} {shown}")
    except BinNetError as exc:
        lines.append(f"Không đúng cấu trúc TLV ({exc}); {len(raw)} byte")
        strings = [m.group().decode("utf-8", "ignore") for m in _TEXT_RUN.finditer(raw)]
        if strings:
            lines.append("Chuỗi dò được (chưa lọc): " + " | ".join(strings[:20]))
    lines.append("Hex:")
    for off in range(0, min(len(raw), hex_limit), 16):
        chunk = raw[off:off + 16]
        text = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        lines.append(f"  {off:04x}  {chunk.hex(' '):<47}  {text}")
    if len(raw) > hex_limit:
        lines.append(f"  … còn {len(raw) - hex_limit} byte")
    return "\n".join(lines)
