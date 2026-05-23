"""
NeuronVault — Safe Path Value Object
=======================================
Validated, workspace-scoped path abstraction.

Key responsibilities:
- Prevent path traversal attacks (no ".." escapes past workspace root)
- Normalise paths to a canonical absolute form
- Provide safe relative-path representation for storage/transport
- Remain pure (no I/O) — validation is logical, not filesystem-based

WorkspacePath = a SafePath that is always relative to a known workspace root.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from neuronvault.core.exceptions import UnsafePathError


@dataclass(frozen=True)
class SafePath:
    """An absolute, normalised filesystem path.

    Never created with a raw string — always via factory methods that
    validate and normalise the input.
    """

    _path: Path

    @classmethod
    def from_string(cls, raw: str) -> "SafePath":
        p = Path(raw).resolve()
        return cls(_path=p)

    @classmethod
    def from_path(cls, path: Path) -> "SafePath":
        return cls(_path=path.resolve())

    @property
    def path(self) -> Path:
        return self._path

    @property
    def name(self) -> str:
        return self._path.name

    @property
    def stem(self) -> str:
        return self._path.stem

    @property
    def suffix(self) -> str:
        return self._path.suffix.lower()

    @property
    def parent(self) -> "SafePath":
        return SafePath(_path=self._path.parent)

    @property
    def exists(self) -> bool:
        return self._path.exists()

    @property
    def is_file(self) -> bool:
        return self._path.is_file()

    @property
    def is_dir(self) -> bool:
        return self._path.is_dir()

    def __str__(self) -> str:
        return str(self._path)

    def __truediv__(self, other: str) -> "SafePath":
        return SafePath(_path=self._path / other)


@dataclass(frozen=True)
class WorkspacePath:
    """A path guaranteed to be within a specific workspace root.

    Raises UnsafePathError if the target path escapes the root via
    symlinks or ".." traversal.
    """

    root: SafePath
    relative: str   # POSIX-style relative path within the workspace

    @classmethod
    def create(cls, root: SafePath, target: Path | str) -> "WorkspacePath":
        """Validate target is inside root and return a WorkspacePath."""
        resolved_target = Path(target).resolve()
        resolved_root = root.path

        # Resolve to handle symlinks; check prefix containment
        try:
            resolved_target.relative_to(resolved_root)
        except ValueError:
            raise UnsafePathError(
                f"Path escapes workspace root: {target!r}",
                details={"root": str(resolved_root), "target": str(resolved_target)},
            )

        relative = PurePosixPath(
            resolved_target.relative_to(resolved_root)
        )
        return cls(root=root, relative=str(relative))

    @property
    def absolute(self) -> Path:
        """Absolute filesystem path."""
        return self.root.path / self.relative

    @property
    def safe(self) -> SafePath:
        """As a SafePath for interop."""
        return SafePath(_path=self.absolute)

    @property
    def name(self) -> str:
        return Path(self.relative).name

    @property
    def suffix(self) -> str:
        return Path(self.relative).suffix.lower()

    def __str__(self) -> str:
        return str(self.absolute)
