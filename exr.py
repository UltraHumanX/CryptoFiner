"""Minimal OpenEXR scanline reader (NONE / ZIPS / ZIP, single- and multi-part),
enough for Blender's multilayer EXR with Cryptomatte passes. Blender's Python
has numpy but no OpenEXR module, so we decode the file ourselves."""

import os
import struct
import zlib
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from . import native

WORKERS = min(8, os.cpu_count() or 1)  # zlib and numpy let go of the GIL, chunks are independent
# 2K x 100 float channels = 1.49 GiB. 8192² x 16 (beauty and three
# RGBA ranks) = 4 GiB before headers. Reserve space for metadata and UV.
MAX_FILE_BYTES = 5 * 1024**3
MAX_OUTPUT_BYTES = 5 * 1024**3
MAX_DECODED_BYTES = 16 * 1024**3
MAGIC = 20000630
COMPRESSION_NAMES = {0: "NONE", 1: "RLE", 2: "ZIPS", 3: "ZIP", 4: "PIZ", 5: "PXR24",
                     6: "B44", 7: "B44A", 8: "DWAA", 9: "DWAB"}
LINES_PER_CHUNK = {0: 1, 2: 1, 3: 16}
PIXEL_DTYPES = {0: np.dtype("<u4"), 1: np.dtype("<f2"), 2: np.dtype("<f4")}


class ExrError(Exception):
    pass


def _cstr(buf, pos):
    end = buf.index(b"\0", pos)
    return buf[pos:end].decode("utf-8", "replace"), end + 1


def _parse_chlist(value):
    channels = []
    pos = 0
    while value[pos] != 0:
        name, pos = _cstr(value, pos)
        ptype, _plinear, xs, ys = struct.unpack_from("<iB3xii", value, pos)
        pos += 16
        if len(channels) >= 8192:
            raise ExrError("Too many channels")
        channels.append((name, ptype, xs, ys))
    return channels


def _parse_part(buf, pos):
    part = {"metadata": {}, "compression": 0}
    while buf[pos] != 0:
        name, pos = _cstr(buf, pos)
        atype, pos = _cstr(buf, pos)
        (size,) = struct.unpack_from("<i", buf, pos)
        pos += 4
        if size<0 or pos+size>min(len(buf),256*1024**2):raise ExrError("Invalid attribute length")
        value = buf[pos:pos + size]
        pos += size
        if name == "channels":
            part["channels"] = _parse_chlist(value)
        elif name == "compression":
            part["compression"] = value[0]
        elif name == "dataWindow":
            part["dataWindow"] = struct.unpack("<iiii", value)
        elif name == "chunkCount":
            part["chunkCount"] = struct.unpack("<i", value)[0]
        elif atype == "string":
            part["metadata"][name] = value.decode("utf-8", "replace")
    return part, pos + 1


def _full_name(part, channel):
    """In multi-part files a channel may be named relative to its part."""
    prefix = part["metadata"].get("name")
    if not prefix or channel.startswith(prefix + "."):
        return channel
    return prefix + "." + channel


def read_file(path, check=lambda: None):
    with open(path,"rb") as f:
        n=os.fstat(f.fileno()).st_size
        if n<9 or n>MAX_FILE_BYTES:raise ExrError("EXR size outside limits")
        check()
        buf = bytearray(n)
        view = memoryview(buf)
        for start in range(0, n, 8 << 20):
            check()
            chunk = view[start:start + (8 << 20)]
            if f.readinto(chunk) != len(chunk):
                raise ExrError("Short read")
        check()
        return buf

def read_header(buf):
    try:return _header(buf)
    except (ValueError,IndexError,KeyError,struct.error,OverflowError) as e:
        raise ExrError("Invalid EXR header") from e

def _header(buf):
    magic, version = struct.unpack_from("<ii", buf, 0)
    if magic != MAGIC:
        raise ExrError("Not an OpenEXR file")
    multipart = bool(version & 0x1000)
    if version & 0x200 and not multipart:
        raise ExrError("Tiled EXR is not supported")
    pos = 8
    parts = []
    if multipart:
        while buf[pos] != 0:
            part, pos = _parse_part(buf, pos)
            parts.append(part)
            if len(parts)>4096:raise ExrError("Too many parts")
        pos += 1
    else:
        part, pos = _parse_part(buf, pos)
        parts.append(part)

    header = {"parts": parts, "channels": [], "metadata": {}, "multipart": multipart}
    for i, part in enumerate(parts):
        xmin, ymin, xmax, ymax = part["dataWindow"]
        w,h=xmax-xmin+1,ymax-ymin+1
        if min(w,h)<1 or max(w,h)>131072 or w*h>2**29:raise ExrError("Invalid data window")
        if not part.get("channels") or len(part["channels"])>8192:raise ExrError("Invalid channels")
        if any(t not in PIXEL_DTYPES or xs != 1 or ys != 1 for _, t, xs, ys in part["channels"]):
            raise ExrError("Unsupported channel type or sampling")
        if len({c[0] for c in part["channels"]}) != len(part["channels"]):
            raise ExrError("Duplicate channels")
        if part["compression"] not in LINES_PER_CHUNK:raise ExrError("Unsupported compression")
        lpc=LINES_PER_CHUNK[part["compression"]]
        part["index"]=i
        part["chunks"] = part.get("chunkCount", (ymax - ymin + lpc) // lpc)
        if part["chunks"]!=(h+lpc-1)//lpc or pos+8*part["chunks"]>len(buf):raise ExrError("Invalid chunk table")
        part["offsets"] = struct.unpack_from("<%dQ" % part["chunks"], buf, pos)
        pos += 8 * part["chunks"]
        header["metadata"].update(part["metadata"])
        for name, ptype, xs, ys in part.get("channels", []):
            header["channels"].append((_full_name(part, name), ptype, xs, ys))
    if len({c[0] for c in header["channels"]}) != len(header["channels"]):
        raise ExrError("Ambiguous multipart channel names")
    total=0
    intervals=[]
    for part in parts:
        xmin,ymin,xmax,ymax=part["dataWindow"]
        width=xmax-xmin+1
        stride=width*sum(PIXEL_DTYPES[ch[1]].itemsize for ch in part["channels"])
        head=12 if multipart else 8
        step=LINES_PER_CHUNK[part["compression"]]
        for j,off in enumerate(part["offsets"]):
            if off<pos or off+head>len(buf):raise ExrError("Invalid chunk offset")
            if multipart and struct.unpack_from("<i",buf,off)[0]!=part["index"]:raise ExrError("Wrong part")
            y,n=struct.unpack_from("<ii",buf,off+head-8)
            expected=min(step,ymax-y+1)*stride
            if y!=ymin+j*step or not 0<n<=expected<=256*1024**2 or off+head+n>len(buf) or (not part["compression"] and n!=expected):
                raise ExrError("Invalid scanline block")
            intervals.append((off,off+head+n))
            total+=expected
            if total>MAX_DECODED_BYTES or len(intervals)>2000000:raise ExrError("EXR too large")
    intervals.sort()
    if any(a[1]>b[0] for a,b in zip(intervals,intervals[1:])):raise ExrError("Overlapping chunks")
    return header


def _undo_zip(data, expected):
    if not 0<expected<=256*1024**2:raise ExrError("Invalid ZIP size")
    z=zlib.decompressobj()
    try:t=np.frombuffer(z.decompress(data,expected+1),dtype=np.uint8)
    except zlib.error as e:raise ExrError("Invalid ZIP data") from e
    if t.size!=expected or not z.eof or z.unused_data or z.unconsumed_tail:
        raise ExrError("Corrupted ZIP chunk")
    if native.lib and expected:
        out = np.empty_like(t)
        native.lib.undo(t.ctypes.data, out.ctypes.data, t.size)
        return out
    # Predictor: each byte was stored as a delta (+128) from the previous one.
    # uint8 wraps around at 256 by itself, which is what the format wants.
    d = t - np.uint8(128)
    d[0] = t[0]
    t = np.cumsum(d, dtype=np.uint8)
    # The two halves hold the even and odd bytes of the original stream.
    out = np.empty_like(t)
    half = (t.size + 1) // 2
    out[0::2] = t[:half]
    out[1::2] = t[half:]
    return out


def _read_part(buf, part, multipart, wanted, result,check):
    xmin, ymin, xmax, ymax = part["dataWindow"]
    width, height = xmax - xmin + 1, ymax - ymin + 1

    # Byte layout of one scanline: channels in header order, each `width` values.
    layout = []
    line_bytes = 0
    for name, ptype, xs, ys in part["channels"]:
        if xs != 1 or ys != 1:
            raise ExrError("Subsampled channels are not supported")
        dt = PIXEL_DTYPES[ptype]
        layout.append((_full_name(part, name), dt, line_bytes))
        line_bytes += dt.itemsize * width
    keep = [c for c in layout if wanted is None or wanted(c[0])]
    if not keep:
        return
    comp = part["compression"]
    if part["metadata"].get("type", "scanlineimage") != "scanlineimage":
        raise ExrError("Tiled EXR is not supported")
    if comp not in LINES_PER_CHUNK:
        raise ExrError("EXR compression %s is not supported, save with ZIP"
                       % COMPRESSION_NAMES.get(comp, comp))
    for name, dt, _ in keep:
        result[name] = np.zeros((height, width), dtype=dt)

    lpc = LINES_PER_CHUNK[comp]
    head = 12 if multipart else 8  # multi-part chunks start with the part number

    def read_chunk(off):
        check()
        y, size = struct.unpack_from("<ii", buf, off + head - 8)
        row = y - ymin
        lines = min(lpc, height - row)
        expected = lines * line_bytes
        data = memoryview(buf)[off + head:off + head + size]
        if comp == 0 or size == expected:
            raw = np.frombuffer(data, dtype=np.uint8)
        else:
            raw = _undo_zip(data, expected)
        raw = raw.reshape(lines, line_bytes)
        for name, dt, start in keep:
            part_bytes = raw[:, start:start + dt.itemsize * width]
            result[name][row:row + lines] = np.ascontiguousarray(part_bytes).view(dt)

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for i in range(0,len(part["offsets"]),64):
            check()
            list(pool.map(read_chunk,part["offsets"][i:i+64]))


def read_channels(path, wanted=None, buf=None,check=lambda:None):
    """Return (header, {channel_name: 2D array}) for channels accepted by
    `wanted(name) -> bool` (all channels when None). Rows are top-down.
    `buf` is the file's bytes, if they have been read already."""
    if buf is None:
        buf=read_file(path, check)
    header = read_header(buf)
    result = {}
    budget=MAX_OUTPUT_BYTES
    for part in header["parts"]:
        check()
        x,y,X,Y=part["dataWindow"]
        budget-=(X-x+1)*(Y-y+1)*sum(PIXEL_DTYPES[t].itemsize for name,t,*_ in part["channels"] if wanted is None or wanted(_full_name(part,name)))
        if budget<0:raise ExrError("Channel allocation exceeds limit")
        _read_part(buf, part, header["multipart"], wanted, result,check)
    return header, result
