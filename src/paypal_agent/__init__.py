"""PayPal agent application, tool discovery, sandbox operations and evaluations."""
import sys as _sys

from ._compat import legacy_modules as _legacy_modules

if _legacy_modules not in _sys.meta_path:
    _sys.meta_path.append(_legacy_modules)
