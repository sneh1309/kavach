"""Personal trading agent: deterministic signals + risk engine, LLM only for news."""
import warnings as _w

# requests warns at import time when its optional encoding helper can't load (harmless; seen on very long
# install paths on Windows). Silence it here, before any submodule imports requests, so logs stay clean.
_w.filterwarnings("ignore", message=".*character detection dependency.*")
