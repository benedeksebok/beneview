#!/usr/bin/env python3
"""Hides the tab bar and the path bar of the DMG window by editing the .DS_Store Finder wrote.

Finder's AppleScript cannot turn these off for a single window, and without this they take space
from the window, so the bottom of the background picture would be cut off.

Usage: dmg_window_flags.py <volume>/.DS_Store
Exit code 2: Finder did not keep the background picture or the free arrangement of the icons.

.DS_Store layout (all offsets count from byte 4): a header pointing to the buddy allocator's root block,
which lists every block's address and the "DSDB" B-tree. Finder's files hold a single leaf node,
whose records (file name, code, type, value) are rewritten here in place: the node block has room to spare.
"""
import plistlib
import struct
import sys

path = sys.argv[1]
try:
    data = bytearray(open(path, "rb").read())
except FileNotFoundError:
    sys.exit(2)  # Finder has not saved the window yet


def u32(offset):
    return struct.unpack_from(">I", data, offset + 4)[0]


def block(number):
    address = addresses[number]
    return address & ~0x1F, 1 << (address & 0x1F)  # offset, size


assert data[4:8] == b"Bud1", "not a .DS_Store file"
root = u32(4)
addresses = [u32(root + 8 + 4 * i) for i in range(u32(root))]
toc = root + 8 + 4 * ((len(addresses) + 255) // 256 * 256)
dsdb = None
for _ in range(u32(toc)):
    toc += 4
    length = data[toc + 4]
    name = bytes(data[toc + 5:toc + 5 + length])
    toc += 1 + length
    if name == b"DSDB":
        dsdb = u32(toc)
assert dsdb is not None, "no DSDB tree"
db_offset, _ = block(dsdb)
node_number, levels = u32(db_offset), u32(db_offset + 4)
assert levels == 0, "only single-node trees are supported"
node_offset, node_size = block(node_number)
assert u32(node_offset) == 0, "expected a leaf node"

# Read the records.
sizes = {b"long": 4, b"shor": 4, b"bool": 1, b"type": 4, b"comp": 8, b"dutc": 8}
records, p = [], node_offset + 8
for _ in range(u32(node_offset + 4)):
    n = u32(p)
    start, p = p, p + 4 + 2 * n + 4  # length, UTF-16 name, 4-letter code
    kind = bytes(data[p + 4:p + 8])
    p += 4
    if kind in (b"blob", b"ustr"):
        length = u32(p) * (2 if kind == b"ustr" else 1)
        p += 4 + length
    else:
        p += sizes[kind]
    records.append(bytes(data[start + 4:p + 4]))

# Check that Finder kept the icon view settings ("icvp"): a background picture and free arrangement.
complete = False
for record in records:
    head = struct.pack(">I", 1) + ".".encode("utf-16-be") + b"icvpblob"
    if record.startswith(head):
        options = plistlib.loads(record[len(head) + 4:])
        complete = options.get("backgroundType") == 2 and options.get("arrangeBy") == "none"

# Change the window settings ("bwsp") of the volume's own folder (".").
for i, record in enumerate(records):
    head = struct.pack(">I", 1) + ".".encode("utf-16-be") + b"bwspblob"
    if record.startswith(head):
        settings = plistlib.loads(record[len(head) + 4:])
        settings.update(ShowTabView=False, ShowPathbar=False, ShowStatusBar=False, ShowToolbar=False, ShowSidebar=False)
        blob = plistlib.dumps(settings, fmt=plistlib.FMT_BINARY)
        records[i] = head + struct.pack(">I", len(blob)) + blob
        break
else:
    sys.exit("no window settings for the volume in " + path)

body = struct.pack(">II", 0, len(records)) + b"".join(records)
assert len(body) <= node_size, "the records no longer fit into their node"
data[node_offset + 4:node_offset + 4 + node_size] = body.ljust(node_size, b"\0")
open(path, "wb").write(data)
sys.exit(0 if complete else 2)
