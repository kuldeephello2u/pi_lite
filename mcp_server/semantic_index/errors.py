"""errors.py: Typed fail-closed exception hierarchy for the Phase 12B.1 Semantic Index Foundation."""
from __future__ import annotations


class SemanticIndexError(Exception):
    """Base error for generation-safe semantic index operations."""


class GenerationNotFoundError(SemanticIndexError):
    """Raised when a requested generation or active generation pointer does not exist."""


class GenerationStateError(SemanticIndexError):
    """Raised on an illegal generation lifecycle state transition."""


class GenerationConflictError(SemanticIndexError):
    """Raised when concurrent writers conflict on workspace publication state."""


class GenerationIntegrityError(SemanticIndexError):
    """Raised when referential integrity, validation, or fingerprint checks fail."""


class GenerationPinnedError(SemanticIndexError):
    """Raised when attempting to delete a generation still pinned by active readers."""


class WriterBusyError(SemanticIndexError):
    """Raised when a semantic index writer lock cannot be acquired within timeout."""


class SchemaMismatchError(SemanticIndexError):
    """Raised when the on-disk SQLite schema version is incompatible or missing tables."""


class IndexCorruptionError(SemanticIndexError):
    """Raised when SQLite corruption or structural checksum mismatch is detected."""


class QuarantineError(SemanticIndexError):
    """Raised when diagnostic quarantine cannot safely preserve failure evidence."""


class FingerprintUnavailableError(SemanticIndexError):
    """Raised when VCS, config, or source state is unknown and must fail closed."""


class SnapshotStaleError(GenerationConflictError):
    """Raised when source inputs, overlays, or config mutated during build before publication."""


class UnsupportedLanguageError(SemanticIndexError):
    """Raised fail-closed when an unsupported language is encountered by a reduced extractor."""

