"""eprj3-guard: Deterministic .eprj3 parser, verifier, semantic diff/merge, CLI & MCP server."""

__version__ = "0.1.0"

from .models import (
    AssemblyVariant,
    CheckFinding,
    DesignRules,
    DiffEntry,
    Eprj3Project,
    LogRecord,
    MergeConflict,
    MergeResult,
    PcbDocument,
    SchematicPage,
)
from .parser import parse_eprj3_project, parse_log_file, serialize_log_records, write_log_records

__all__ = [
    "__version__",
    "AssemblyVariant",
    "CheckFinding",
    "DesignRules",
    "DiffEntry",
    "Eprj3Project",
    "LogRecord",
    "MergeConflict",
    "MergeResult",
    "PcbDocument",
    "SchematicPage",
    "parse_eprj3_project",
    "parse_log_file",
    "serialize_log_records",
    "write_log_records",
]
