"""Local Windows scanner subprocess. No database, path or session input."""

import ctypes as ct
import sys


def scan(raw: bytes) -> int:
    if not raw or len(raw) > 8 * 1024 * 1024:
        return 2
    amsi = ct.WinDLL("amsi.dll", winmode=0x800)
    context = ct.c_void_p()
    if amsi.AmsiInitialize(ct.c_wchar_p("TaqaMind CSV intake"), ct.byref(context)) != 0:
        return 2
    try:
        result = ct.c_uint32(0xFFFFFFFF)
        status = amsi.AmsiScanBuffer(
            context, ct.c_char_p(raw), len(raw), ct.c_wchar_p("dataset.csv"), None, ct.byref(result)
        )
        if status != 0:
            return 2
        return 0 if result.value in (0, 1) else 1
    finally:
        amsi.AmsiUninitialize(context)


if __name__ == "__main__":
    sys.exit(scan(sys.stdin.buffer.read(8 * 1024 * 1024 + 1)))
