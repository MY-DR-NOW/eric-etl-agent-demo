"""Test package.

On Python 3.11+ an unclosed sqlite3 connection is only freed by the garbage collector, and Windows cannot delete a database file
that is still open. Run a collection before each temporary folder is removed so a missed close cannot fail the cleanup.
"""

import gc
import tempfile

_cleanup = tempfile.TemporaryDirectory.cleanup


def _collect_then_cleanup(self: tempfile.TemporaryDirectory) -> None:  # type: ignore[type-arg]
    gc.collect()
    _cleanup(self)


tempfile.TemporaryDirectory.cleanup = _collect_then_cleanup  # type: ignore[method-assign]
