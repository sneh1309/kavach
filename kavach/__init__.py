"""Personal trading agent: deterministic signals + risk engine, LLM only for news."""
import warnings as _w

# requests warns at import time when its optional encoding helper can't load (harmless; seen on very long
# install paths on Windows). Silence it here, before any submodule imports requests, so logs stay clean.
_w.filterwarnings("ignore", message=".*character detection dependency.*")


def _short_sys_path() -> None:
    """Windows: compiled libraries (curl_cffi, charset_normalizer) fail to load with 'filename or extension is
    too long' when the install folder is deep (path near 260 chars). Point long sys.path entries at their short
    8.3 names so those DLLs load and Yahoo data uses the supported client. No-op elsewhere or when short already."""
    import sys
    if sys.platform != "win32":
        return
    try:
        import ctypes
        get_short = ctypes.windll.kernel32.GetShortPathNameW
    except Exception:
        return
    for i, p in enumerate(sys.path):
        if not p or len(p) < 120:
            continue
        buf = ctypes.create_unicode_buffer(1024)
        if get_short(p, buf, 1024) and 0 < len(buf.value) < len(p):
            sys.path[i] = buf.value


_short_sys_path()
