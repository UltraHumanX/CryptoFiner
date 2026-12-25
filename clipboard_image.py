"""Prepare the display-referred Viewer snapshot without accessing Blender from a worker."""
import ctypes as ct
import struct
import zlib

import numpy as np


def encode(pixels, masks):
    """Blender stores premultiplied RGBA bottom-up. PNG stores straight RGBA top-down."""
    height, width = pixels.shape[:2]
    coverage = None
    if masks:
        coverage = np.zeros((height, width), dtype=np.float32)
        for mask, window in masks:
            coverage[window] += np.floor(np.clip(mask, 0, 1) * 255 + .5)
        if not coverage.any():
            raise ValueError("Selection has no visible pixels")
    rgba = np.empty((height, width, 4), dtype=np.uint8)
    for start in range(0, height, 128):
        rows = slice(start, start + 128)
        src = pixels[::-1][rows]
        alpha = src[..., 3]
        rgb = np.zeros_like(src[..., :3])
        np.divide(src[..., :3], alpha[..., None], out=rgb, where=alpha[..., None] > 0)
        np.clip(rgb, 0, 1, out=rgb)
        rgba[rows, :, :3] = rgb * 255 + .5
        a = np.clip(alpha, 0, 1) * 255
        if coverage is not None:
            np.minimum(a, coverage[rows], out=a)
        rgba[rows, :, 3] = a + .5
        rgba[rows][a < .5] = 0

    def chunk(tag, data):
        crc = zlib.crc32(data, zlib.crc32(tag))
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    scan = np.empty((height, width * 4 + 1), dtype=np.uint8)
    scan[:, 0] = 0
    scan[:, 1:] = rgba.reshape(height, -1)
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(scan, 1)) + chunk(b"IEND", b""))
    del scan
    header = bytearray(124)
    struct.pack_into("<IiiHHII", header, 0, 124, width, -height, 1, 32, 3, rgba.nbytes)
    struct.pack_into("<5I", header, 40, 0xff0000, 0xff00, 0xff, 0xff000000, 0x73524742)
    struct.pack_into("<I", header, 108, 4)
    rgba[:, :, [0, 2]] = rgba[:, :, [2, 0]]
    return png, bytes(header) + rgba.tobytes()


def publish(payload, sequence):
    """Commit prepared formats on the window thread. Windows owns transferred handles."""
    user = ct.WinDLL("user32", use_last_error=True)
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    ptr = ct.c_void_p
    user.GetActiveWindow.restype = ptr
    user.OpenClipboard.argtypes = [ptr]
    user.SetClipboardData.argtypes = [ct.c_uint, ptr]
    user.SetClipboardData.restype = ptr
    kernel.GlobalAlloc.argtypes = [ct.c_uint, ct.c_size_t]
    kernel.GlobalAlloc.restype = ptr
    kernel.GlobalLock.argtypes = kernel.GlobalUnlock.argtypes = kernel.GlobalFree.argtypes = [ptr]
    kernel.GlobalLock.restype = kernel.GlobalFree.restype = ptr
    hwnd = user.GetActiveWindow()
    fmt = user.RegisterClipboardFormatW("PNG")
    if not hwnd or not fmt:
        raise OSError("Keep Blender active and try again.")
    handles = {}
    try:
        for kind, data in zip((fmt, 17), payload):  # PNG and CF_DIBV5
            handle = kernel.GlobalAlloc(2, len(data))
            if not handle:
                raise MemoryError
            handles[kind] = handle
            dst = kernel.GlobalLock(handle)
            if not dst:
                raise ct.WinError(ct.get_last_error())
            try:
                ct.memmove(dst, data, len(data))
            finally:
                kernel.GlobalUnlock(handle)
        if not user.OpenClipboard(hwnd):
            raise OSError("Clipboard busy. Try again.")
        try:
            if user.GetClipboardSequenceNumber() != sequence:
                raise OSError("Clipboard changed. Copy again.")
            if not user.EmptyClipboard():
                raise ct.WinError(ct.get_last_error())
            for kind in tuple(handles):
                if user.SetClipboardData(kind, handles[kind]):
                    del handles[kind]
            if len(handles) == 2:
                raise ct.WinError(ct.get_last_error())
            if handles:
                missing = "PNG" if fmt in handles else "DIBV5"
                raise OSError("%s failed. Copy again." % missing)
        finally:
            user.CloseClipboard()
    finally:
        for handle in handles.values():
            kernel.GlobalFree(handle)
