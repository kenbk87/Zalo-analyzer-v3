"""Dựng ảnh NTFS tối giản để kiểm thử `core.evidence.ntfs` (không cần ảnh thật).

Ảnh chỉ có boot sector, bảng MFT (2 extent để thử MFT phân mảnh) và dữ liệu tệp —
đủ cho bộ đọc của dự án, không phải ảnh NTFS hoàn chỉnh để gắn kết (mount).
"""
from __future__ import annotations

import struct
from pathlib import Path

CLUSTER = 4096
RECORD = 1024
MFT_LCN = 4
MFT_RUNS = [(4, 2), (7, 2), (10, 2), (13, 2)]   # 8 cụm = 32 bản ghi, MFT bị phân mảnh
DATA_LCN = 32
TOTAL_CLUSTERS = 64


def _runlist(runs: list[tuple[int, int]]) -> bytes:
    out = bytearray()
    previous = 0
    for lcn, count in runs:
        delta = lcn - previous
        out.append((4 << 4) | 2)
        out += count.to_bytes(2, "little")
        out += delta.to_bytes(4, "little", signed=True)
        previous = lcn
    out.append(0)
    return bytes(out)


def _file_name_attr(name: str, parent: int, namespace: int = 3) -> bytes:
    encoded = name.encode("utf-16-le")
    value = (
        struct.pack("<Q", parent)
        + b"\x00" * 48
        + struct.pack("<II", 0, 0)
        + bytes([len(name), namespace])
        + encoded
    )
    total = (24 + len(value) + 7) & ~7
    attr = bytearray(total)
    struct.pack_into("<IIBBHHH", attr, 0, 0x30, total, 0, 0, 0, 0, 0)
    struct.pack_into("<IHB", attr, 16, len(value), 24, 0)
    attr[24:24 + len(value)] = value
    return bytes(attr)


def _data_attr(runs: list[tuple[int, int]], size: int) -> bytes:
    runlist = _runlist(runs)
    last_vcn = (sum(count for _, count in runs) * CLUSTER) // CLUSTER - 1
    total = (64 + len(runlist) + 7) & ~7
    attr = bytearray(total)
    struct.pack_into("<IIBBHHH", attr, 0, 0x80, total, 1, 0, 0, 0, 0)
    struct.pack_into("<QQHHIQQQ", attr, 16, 0, last_vcn, 64, 0, 0, size, size, size)
    attr[64:64 + len(runlist)] = runlist
    return bytes(attr)


def _record(name: str, parent: int, is_dir: bool, attrs: list[bytes],
            names: list[tuple[str, int, int]] | None = None) -> bytes:
    record = bytearray(RECORD)
    record[0:4] = b"FILE"
    struct.pack_into("<HH", record, 4, 48, 3)
    struct.pack_into("<HH", record, 16, 1, 1)
    struct.pack_into("<H", record, 20, 56)
    struct.pack_into("<H", record, 22, 3 if is_dir else 1)
    record[48:56] = struct.pack("<HHH", 1, 2, 3)
    position = 56
    file_names = [_file_name_attr(*item) for item in (names or [(name, parent, 3)])]
    for attr in [*file_names, *attrs]:
        record[position:position + len(attr)] = attr
        position += len(attr)
    struct.pack_into("<I", record, position, 0xFFFFFFFF)
    position += 8
    struct.pack_into("<I", record, 24, position)
    struct.pack_into("<I", record, 28, RECORD)
    for sector in range(1, 3):
        offset = sector * 512 - 2
        record[offset:offset + 2] = b"\x01\x00"
    return bytes(record)


def _record_offset(index: int) -> int:
    remaining = index
    for lcn, count in MFT_RUNS:
        capacity = count * CLUSTER // RECORD
        if remaining < capacity:
            return lcn * CLUSTER + remaining * RECORD
        remaining -= capacity
    raise ValueError("bản ghi vượt quá vùng MFT của ảnh thử")


def build_ntfs_image(path: str | Path, tree: dict[str, bytes],
                     short_names: dict[str, str] | None = None) -> Path:
    """Tạo ảnh NTFS tại `path` chứa các tệp `tree` (đường dẫn POSIX → nội dung).

    `short_names` thêm tên 8.3 (DOS) cho tệp, đứng trước tên dài trong bản ghi MFT.
    """
    target = Path(path)
    image = bytearray(TOTAL_CLUSTERS * CLUSTER)
    boot = bytearray(512)
    boot[0:3] = b"\xebR\x90"
    boot[3:11] = b"NTFS    "
    struct.pack_into("<H", boot, 11, 512)
    boot[13] = CLUSTER // 512
    struct.pack_into("<Q", boot, 40, (TOTAL_CLUSTERS * CLUSTER) // 512)
    struct.pack_into("<Q", boot, 48, MFT_LCN)
    struct.pack_into("<Q", boot, 56, 2)
    struct.pack_into("<b", boot, 64, -10)
    boot[510:512] = b"\x55\xaa"
    image[0:512] = boot

    mft_size = sum(count for _, count in MFT_RUNS) * CLUSTER
    records: list[tuple[int, bytes]] = [(0, _record("$MFT", 0, False, [_data_attr(MFT_RUNS, mft_size)]))]
    dirs: dict[str, int] = {"": 1}
    records.append((1, _record("ROOT", 1, True, [])))
    next_index = 2
    data_lcn = DATA_LCN

    for relative, payload in tree.items():
        parts = Path(relative).parts
        parent_path = ""
        for part in parts[:-1]:
            child = f"{parent_path}/{part}" if parent_path else part
            if child not in dirs:
                dirs[child] = next_index
                records.append((next_index, _record(part, dirs[parent_path], True, [])))
                next_index += 1
            parent_path = child
        clusters = max(1, (len(payload) + CLUSTER - 1) // CLUSTER)
        if clusters >= 2:                       # tệp bị phân mảnh thành 2 extent, cách nhau 1 cụm
            runs = [(data_lcn, 1), (data_lcn + clusters + 1, clusters - 1)]
            data_lcn += 2 * clusters
        else:
            runs = [(data_lcn, clusters)]
            data_lcn += clusters + 1
        offset = 0
        for lcn, count in runs:
            length = min(count * CLUSTER, len(payload) - offset)
            if lcn * CLUSTER + length <= len(image):
                image[lcn * CLUSTER:lcn * CLUSTER + length] = payload[offset:offset + length]
            offset += length
        alias = (short_names or {}).get(relative)
        names = [(alias, dirs[parent_path], 2), (parts[-1], dirs[parent_path], 1)] if alias else None
        records.append((
            next_index,
            _record(parts[-1], dirs[parent_path], False, [_data_attr(runs, len(payload))], names),
        ))
        next_index += 1

    for index, record in records:
        offset = _record_offset(index)
        image[offset:offset + RECORD] = record
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(bytes(image))
    return target
