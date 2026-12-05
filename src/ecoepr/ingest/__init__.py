"""Reading files and loading the database.

All I/O lives here, so the engine can stay pure. Deliberately thin: this is the
smallest slice of PRD phase 2 that phase 1 needs, which is file reading with
content hashing plus a loader. Column mapping, fuzzy header matching, battery
master CRUD and the Tally adapter belong to phase 2 and are not here.
"""

from .readers import FileRead, file_sha256, read_tabular

__all__ = ["FileRead", "file_sha256", "read_tabular"]
