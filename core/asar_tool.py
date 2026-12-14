"""pure-python electron asar reader, patcher, and integrity verifier."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import pathlib
import struct
from typing import Any

BLOCK_SIZE = 4 * 1024 * 1024  # 4 mb default electron integrity block size


def compute_integrity(data: bytes, block_size: int = BLOCK_SIZE) -> dict[str, Any]:
    """compute electron asar sha256 file and block integrity metadata."""
    file_hash = hashlib.sha256(data).hexdigest()
    blocks: list[str] = []
    if not data:
        blocks.append(hashlib.sha256(b"").hexdigest())
    else:
        for i in range(0, len(data), block_size):
            blocks.append(hashlib.sha256(data[i : i + block_size]).hexdigest())
    return {
        "algorithm": "SHA256",
        "hash": file_hash,
        "blockSize": block_size,
        "blocks": blocks,
    }


def read_asar_header(asar_path: pathlib.Path) -> tuple[dict[str, Any], int]:
    """read pickle header and return (header_dict, data_offset)."""
    with asar_path.open("rb") as f:
        prefix = f.read(16)
        if len(prefix) < 16:
            raise ValueError(f"invalid asar archive (too small): {asar_path}")
        p1_size, header_size, _p2_size, json_len = struct.unpack("<IIII", prefix)
        if p1_size != 4:
            raise ValueError(f"unexpected asar pickle header size: {p1_size}")
        raw_json = f.read(json_len)
        if len(raw_json) != json_len:
            raise ValueError("truncated asar json header")
        header = json.loads(raw_json.decode("utf-8"))
        data_offset = 8 + header_size
    return header, data_offset


def _locate_entry(header: dict[str, Any], rel_path: str) -> dict[str, Any] | None:
    parts = [p for p in rel_path.replace("\\", "/").split("/") if p]
    node: dict[str, Any] = header
    for part in parts:
        files = node.get("files")
        if not isinstance(files, dict) or part not in files:
            return None
        node = files[part]
    return node


def read_asar_file(asar_path: pathlib.Path, rel_path: str) -> bytes:
    """read a single packed file from an asar archive."""
    header, data_offset = read_asar_header(asar_path)
    entry = _locate_entry(header, rel_path)
    if entry is None or "files" in entry:
        raise FileNotFoundError(f"path not found in asar: {rel_path}")
    if entry.get("unpacked"):
        raise ValueError(f"entry is unpacked and stored outside asar: {rel_path}")
    offset = int(entry["offset"])
    size = int(entry["size"])
    with asar_path.open("rb") as f:
        f.seek(data_offset + offset)
        data = f.read(size)
    if len(data) != size:
        raise ValueError(f"truncated payload for {rel_path}: expected {size}, got {len(data)}")
    return data


def _insert_or_replace_entry(
    header: dict[str, Any],
    rel_path: str,
    new_size: int,
    new_integrity: dict[str, Any],
) -> None:
    parts = [p for p in rel_path.replace("\\", "/").split("/") if p]
    if not parts:
        raise ValueError("replacement path cannot be empty")
    node = header
    for part in parts[:-1]:
        files = node.setdefault("files", {})
        child = files.get(part)
        if not isinstance(child, dict) or "files" not in child:
            child = {"files": {}}
            files[part] = child
        node = child
    files = node.setdefault("files", {})
    leaf = files.get(parts[-1])
    new_entry: dict[str, Any] = {
        "size": new_size,
        "offset": "0",
        "integrity": new_integrity,
    }
    if isinstance(leaf, dict) and leaf.get("executable"):
        new_entry["executable"] = True
    files[parts[-1]] = new_entry


def patch_asar(
    src_asar: pathlib.Path,
    replacements: dict[str, bytes],
    dst_asar: pathlib.Path,
) -> dict[str, Any]:
    """copy src_asar to dst_asar while replacing/inserting specific files losslessly."""
    src_header, src_data_offset = read_asar_header(src_asar)
    normalized_rep: dict[str, bytes] = {
        "/".join(p for p in k.replace("\\", "/").split("/") if p): v
        for k, v in replacements.items()
    }

    new_header = copy.deepcopy(src_header)
    for rel_path, content in normalized_rep.items():
        _insert_or_replace_entry(new_header, rel_path, len(content), compute_integrity(content))

    # collect payloads in deterministic tree order while assigning new packed offsets
    payload_plan: list[tuple[str, int | None, int, bytes | None]] = []
    running_offset = 0
    stats = {"packed_files": 0, "unpacked_files": 0, "replaced_files": len(normalized_rep)}

    def walk_and_assign(new_node: dict[str, Any], old_node: dict[str, Any] | None, prefix: str) -> None:
        nonlocal running_offset
        new_files = new_node.get("files")
        if not isinstance(new_files, dict):
            return
        old_files = old_node.get("files") if isinstance(old_node, dict) else None
        for name, entry in new_files.items():
            rel = f"{prefix}/{name}" if prefix else name
            old_entry = old_files.get(name) if isinstance(old_files, dict) else None
            if "files" in entry:
                walk_and_assign(entry, old_entry, rel)
                continue
            if entry.get("unpacked") or "link" in entry:
                stats["unpacked_files"] += 1
                continue
            stats["packed_files"] += 1
            if rel in normalized_rep:
                data = normalized_rep[rel]
                entry["size"] = len(data)
                entry["offset"] = str(running_offset)
                running_offset += len(data)
                payload_plan.append((rel, None, len(data), data))
            else:
                if not isinstance(old_entry, dict) or "offset" not in old_entry:
                    raise ValueError(f"missing source offset for {rel}")
                old_off = int(old_entry["offset"])
                old_size = int(old_entry["size"])
                entry["offset"] = str(running_offset)
                running_offset += old_size
                payload_plan.append((rel, old_off, old_size, None))

    walk_and_assign(new_header, src_header, "")

    json_bytes = json.dumps(new_header, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    json_len = len(json_bytes)
    pad_len = (4 - (json_len % 4)) % 4
    padded_json_len = json_len + pad_len
    header_size = 8 + padded_json_len
    pickle_hdr = struct.pack("<IIII", 4, header_size, header_size - 4, json_len)

    dst_asar.parent.mkdir(parents=True, exist_ok=True)
    tmp_dst = dst_asar.with_name(dst_asar.name + ".tmp")
    with src_asar.open("rb") as fin, tmp_dst.open("wb") as fout:
        fout.write(pickle_hdr)
        fout.write(json_bytes)
        if pad_len:
            fout.write(b"\x00" * pad_len)
        for _rel, old_off, size, mem_data in payload_plan:
            if mem_data is not None:
                fout.write(mem_data)
            else:
                assert old_off is not None
                fin.seek(src_data_offset + old_off)
                remaining = size
                while remaining > 0:
                    chunk = fin.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise ValueError("unexpected eof while copying asar payload")
                    fout.write(chunk)
                    remaining -= len(chunk)
    os.replace(tmp_dst, dst_asar)
    stats["file_size"] = dst_asar.stat().st_size
    return stats


def verify_asar(asar_path: pathlib.Path, check_paths: list[str] | None = None) -> dict[str, Any]:
    """verify asar pickle alignment, offsets, and sha256 integrity hashes."""
    file_size = asar_path.stat().st_size
    header, data_offset = read_asar_header(asar_path)
    total_files = 0
    packed_files = 0
    unpacked_files = 0
    packed_entries: list[tuple[str, dict[str, Any]]] = []

    def walk(node: dict[str, Any], prefix: str) -> None:
        nonlocal total_files, packed_files, unpacked_files
        for name, entry in node.get("files", {}).items():
            rel = f"{prefix}/{name}" if prefix else name
            if "files" in entry:
                walk(entry, rel)
            else:
                total_files += 1
                if entry.get("unpacked") or "link" in entry:
                    unpacked_files += 1
                else:
                    packed_files += 1
                    packed_entries.append((rel, entry))

    walk(header, "")

    for rel, entry in packed_entries:
        off = int(entry["offset"])
        size = int(entry["size"])
        if data_offset + off + size > file_size:
            raise ValueError(f"entry exceeds archive bounds: {rel}")

    targets = set(check_paths) if check_paths is not None else {rel for rel, _ in packed_entries}
    checked = 0
    with asar_path.open("rb") as f:
        for rel, entry in packed_entries:
            if rel not in targets:
                continue
            off = int(entry["offset"])
            size = int(entry["size"])
            f.seek(data_offset + off)
            data = f.read(size)
            integ = entry.get("integrity")
            if isinstance(integ, dict) and integ.get("hash"):
                expected = compute_integrity(data, int(integ.get("blockSize") or BLOCK_SIZE))
                if expected["hash"] != integ["hash"] or expected["blocks"] != integ.get("blocks"):
                    raise ValueError(f"integrity mismatch for {rel}")
            checked += 1

    if check_paths is not None:
        found_rels = {rel for rel, _ in packed_entries}
        missing = [p for p in check_paths if p not in found_rels]
        if missing:
            raise FileNotFoundError(f"verified paths missing in asar: {missing}")

    return {
        "total_files": total_files,
        "packed_files": packed_files,
        "unpacked_files": unpacked_files,
        "checked_integrity": checked,
        "file_size": file_size,
    }
