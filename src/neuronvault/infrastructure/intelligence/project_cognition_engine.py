"""
NeuronVault — Project Cognition Engine
========================================
Analyzes workspace structure to produce a ProjectSnapshot — a stable,
inspectable understanding of the project's identity.

Design philosophy:
    - Zero LLM, zero network. All inference is deterministic and rule-based.
    - Every signal is traceable to real file evidence.
    - The engine reads from the WorkspaceOrganizationReport (already computed
      by WorkspaceAnalysisPipeline) plus file_nodes metadata — no new DB queries.
    - Outputs feed directly into WorkspaceMemoryStore via BackgroundAnalysisRunner.

Tech stack detection strategy:
    1. Extension counting — map extensions to canonical language names.
    2. Config file detection — pyproject.toml → Python, package.json → Node.js,
       go.mod → Go, Cargo.toml → Rust, Dockerfile → Docker, etc.
    3. Framework hints — requirements.txt / pyproject.toml content for
       Python frameworks (fastapi, django, flask, torch, pandas).
    4. Normalize by total file count for confidence [0, 1].

Directory role inference:
    Maps each top-level directory to a semantic role using both the directory
    name (src, tests, docs, scripts) and the file categories within it.

Project maturity classification:
    early       < 20 embedded files OR < 3 distinct directories
    developing  20–200 embedded files AND at least some structure
    mature      200+ embedded files AND clear multi-directory layout

Purpose inference (heuristic):
    Reads the first 500 characters of README.md / README.rst / pyproject.toml
    description field if available in the workspace file list.
    Returns None if no such file is found or content is not indexable.
"""

from __future__ import annotations

import dataclasses
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from neuronvault.core.logging import get_logger
from neuronvault.domain.models.memory import (
    ActivityHotspot,
    MemoryType,
    ProjectMaturity,
    ProjectSnapshot,
    TechStackSignal,
    WorkspaceMemoryItem,
)

logger = get_logger(__name__)


# ── Extension → language mapping ──────────────────────────────────────────────

_EXT_TO_LANGUAGE: dict[str, str] = {
    ".py": "Python",
    ".pyx": "Python",
    ".pyi": "Python",
    ".js": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".jsx": "JavaScript",
    ".go": "Go",
    ".rs": "Rust",
    ".java": "Java",
    ".kt": "Kotlin",
    ".swift": "Swift",
    ".cpp": "C++",
    ".cc": "C++",
    ".c": "C",
    ".h": "C/C++",
    ".cs": "C#",
    ".rb": "Ruby",
    ".php": "PHP",
    ".scala": "Scala",
    ".clj": "Clojure",
    ".ex": "Elixir",
    ".exs": "Elixir",
    ".hs": "Haskell",
    ".r": "R",
    ".R": "R",
    ".m": "MATLAB",
    ".sh": "Shell",
    ".bash": "Shell",
    ".zsh": "Shell",
    ".ps1": "PowerShell",
    ".lua": "Lua",
    ".dart": "Dart",
    ".vue": "Vue",
    ".svelte": "Svelte",
}

# Config file names → (tech name, category)
_CONFIG_SIGNALS: dict[str, tuple[str, str]] = {
    "pyproject.toml": ("Python", "framework"),
    "setup.py": ("Python", "framework"),
    "setup.cfg": ("Python", "framework"),
    "requirements.txt": ("Python", "framework"),
    "package.json": ("Node.js", "framework"),
    "package-lock.json": ("Node.js", "framework"),
    "yarn.lock": ("Node.js", "tooling"),
    "pnpm-lock.yaml": ("Node.js", "tooling"),
    "go.mod": ("Go", "framework"),
    "go.sum": ("Go", "tooling"),
    "Cargo.toml": ("Rust", "framework"),
    "Cargo.lock": ("Rust", "tooling"),
    "pom.xml": ("Java/Maven", "framework"),
    "build.gradle": ("Java/Gradle", "framework"),
    "Gemfile": ("Ruby", "framework"),
    "composer.json": ("PHP", "framework"),
    "Dockerfile": ("Docker", "tooling"),
    "docker-compose.yml": ("Docker", "tooling"),
    "docker-compose.yaml": ("Docker", "tooling"),
    ".github": ("GitHub Actions", "tooling"),
    "Makefile": ("Make", "tooling"),
    "justfile": ("Just", "tooling"),
    "CMakeLists.txt": ("CMake", "tooling"),
    "pytest.ini": ("pytest", "tooling"),
    "jest.config.js": ("Jest", "tooling"),
    "jest.config.ts": ("Jest", "tooling"),
    ".eslintrc.js": ("ESLint", "tooling"),
    ".eslintrc.json": ("ESLint", "tooling"),
    "tsconfig.json": ("TypeScript", "framework"),
    "vite.config.ts": ("Vite", "framework"),
    "webpack.config.js": ("Webpack", "tooling"),
    "next.config.js": ("Next.js", "framework"),
    "nuxt.config.ts": ("Nuxt.js", "framework"),
    "angular.json": ("Angular", "framework"),
    "pubspec.yaml": ("Dart/Flutter", "framework"),
    "mix.exs": ("Elixir", "framework"),
    "build.sbt": ("Scala", "framework"),
}

# Python framework hints in requirements.txt or pyproject.toml
_PYTHON_FRAMEWORK_HINTS: dict[str, str] = {
    "fastapi": "FastAPI",
    "django": "Django",
    "flask": "Flask",
    "tornado": "Tornado",
    "starlette": "Starlette",
    "aiohttp": "aiohttp",
    "torch": "PyTorch",
    "tensorflow": "TensorFlow",
    "sklearn": "scikit-learn",
    "scikit-learn": "scikit-learn",
    "pandas": "pandas",
    "numpy": "NumPy",
    "sqlalchemy": "SQLAlchemy",
    "pydantic": "Pydantic",
    "celery": "Celery",
    "alembic": "Alembic",
}

# Directory names → semantic role
_DIR_ROLE_MAP: dict[str, str] = {
    "src": "source",
    "source": "source",
    "lib": "source",
    "app": "source",
    "pkg": "source",
    "cmd": "source",
    "internal": "source",
    "test": "tests",
    "tests": "tests",
    "spec": "tests",
    "__tests__": "tests",
    "e2e": "tests",
    "integration": "tests",
    "doc": "docs",
    "docs": "docs",
    "documentation": "docs",
    "wiki": "docs",
    "config": "config",
    "configs": "config",
    "conf": "config",
    "cfg": "config",
    "settings": "config",
    "data": "data",
    "dataset": "data",
    "datasets": "data",
    "db": "data",
    "migrations": "data",
    "alembic": "data",
    "script": "scripts",
    "scripts": "scripts",
    "bin": "scripts",
    "tools": "scripts",
    "util": "scripts",
    "utils": "scripts",
    "asset": "assets",
    "assets": "assets",
    "static": "assets",
    "public": "assets",
    "images": "assets",
    "media": "assets",
    "examples": "docs",
    "example": "docs",
    "sample": "docs",
    "demo": "docs",
}

# README file names for purpose inference
_README_NAMES = frozenset({
    "readme.md", "readme.rst", "readme.txt", "readme",
    "readme.markdown", "readme.adoc",
})

# Lowercase-keyed version of _CONFIG_SIGNALS for case-insensitive lookup
# Dockerfile, Cargo.toml, Makefile etc. should match regardless of OS case.
_CONFIG_SIGNALS_LOWER: dict[str, tuple[str, str]] = {
    k.lower(): v for k, v in _CONFIG_SIGNALS.items()
}


class ProjectCognitionEngine:
    """Analyzes workspace state to produce a ProjectSnapshot.

    Stateless — one instance is shared safely across async tasks.

    Usage::
        engine = ProjectCognitionEngine()
        snapshot = engine.analyze(
            workspace_id="...",
            file_nodes=[...],      # list of FileNode-like dicts
            report=org_report,     # WorkspaceOrganizationReport (optional)
        )
    """

    def analyze(
        self,
        *,
        workspace_id: str,
        file_nodes: list[dict[str, Any]],
        embedded_count: int = 0,
        report_health: float | None = None,
        report_group_count: int | None = None,
    ) -> ProjectSnapshot:
        """Produce a ProjectSnapshot from workspace file metadata.

        ``file_nodes`` should be a list of dicts with keys:
            path, name, extension, category, size_bytes,
            last_modified_at (ISO 8601 or None), is_embedded, summary (optional)

        This method is synchronous — it performs no I/O.
        """
        total = len(file_nodes)
        logger.debug(
            "cognition_engine.analyze.start",
            workspace_id=workspace_id,
            total_files=total,
        )

        tech_stack = self._detect_tech_stack(file_nodes)
        directory_map = self._map_directories(file_nodes)
        hotspots = self._compute_hotspots(file_nodes)
        maturity = self._classify_maturity(
            file_count=embedded_count or total,
            directory_count=len(directory_map),
        )
        purpose = self._infer_purpose(file_nodes)
        dominant = tech_stack[0].name if tech_stack else None

        logger.info(
            "cognition_engine.analyze.complete",
            workspace_id=workspace_id,
            dominant_language=dominant,
            tech_count=len(tech_stack),
            maturity=maturity,
            has_purpose=purpose is not None,
        )

        return ProjectSnapshot(
            workspace_id=workspace_id,
            tech_stack=tuple(tech_stack),
            project_purpose=purpose,
            directory_map=directory_map,
            activity_hotspots=tuple(hotspots),
            project_maturity=maturity,
            file_count=total,
            embedded_file_count=embedded_count,
            dominant_language=dominant,
        )

    def snapshot_to_memory_value(self, snapshot: ProjectSnapshot) -> dict:
        """Serialize a ProjectSnapshot to a dict for storage in WorkspaceMemoryStore."""
        return {
            "tech_stack": [
                {
                    "name": t.name,
                    "category": t.category,
                    "confidence": t.confidence,
                    "file_count": t.file_count,
                    "evidence_files": list(t.evidence_files),
                }
                for t in snapshot.tech_stack
            ],
            "project_purpose": snapshot.project_purpose,
            "directory_map": snapshot.directory_map,
            "activity_hotspots": [
                {
                    "path": h.path,
                    "is_directory": h.is_directory,
                    "activity_score": h.activity_score,
                    "last_modified_at": h.last_modified_at.isoformat(),
                    "modification_count": h.modification_count,
                }
                for h in snapshot.activity_hotspots
            ],
            "project_maturity": snapshot.project_maturity,
            "file_count": snapshot.file_count,
            "embedded_file_count": snapshot.embedded_file_count,
            "dominant_language": snapshot.dominant_language,
            "snapshoted_at": snapshot.snapshoted_at.isoformat(),
        }

    # ── Detection internals ───────────────────────────────────────────────────

    def _detect_tech_stack(self, file_nodes: list[dict]) -> list[TechStackSignal]:
        """Detect technologies using extension counting + config file signals."""
        total = max(len(file_nodes), 1)
        ext_counter: Counter[str] = Counter()
        name_counter: Counter[str] = Counter()
        framework_hints: set[str] = set()

        file_by_name: dict[str, dict] = {}
        for fn in file_nodes:
            name_lower = fn.get("name", "").lower()
            ext = fn.get("extension", "").lower()
            if ext:
                ext_counter[ext] += 1
            file_by_name[name_lower] = fn

        # Config file signals
        config_signals: dict[str, tuple[int, str, list[str]]] = {}  # name → (count, category, examples)
        for fn in file_nodes:
            name_lower = fn.get("name", "").lower()
            if name_lower in _CONFIG_SIGNALS_LOWER:
                tech_name, cat = _CONFIG_SIGNALS_LOWER[name_lower]
                if tech_name not in config_signals:
                    config_signals[tech_name] = (0, cat, [])
                cnt, cat_, files = config_signals[tech_name]
                config_signals[tech_name] = (cnt + 1, cat_, files + [fn.get("name", "")])

        # Python framework detection from summary field
        for fn in file_nodes:
            name_lower = fn.get("name", "").lower()
            if name_lower in ("requirements.txt", "pyproject.toml"):
                summary = fn.get("summary", "") or ""
                for hint_key, hint_name in _PYTHON_FRAMEWORK_HINTS.items():
                    if hint_key in summary.lower():
                        framework_hints.add(hint_name)

        # Build signals from extension counts
        lang_signals: dict[str, tuple[int, list[str]]] = {}
        for ext, count in ext_counter.items():
            lang = _EXT_TO_LANGUAGE.get(ext)
            if lang:
                if lang not in lang_signals:
                    lang_signals[lang] = (0, [])
                c, exs = lang_signals[lang]
                # Collect example file names
                examples = [
                    fn["name"] for fn in file_nodes
                    if fn.get("extension", "").lower() == ext
                ][:3]
                lang_signals[lang] = (c + count, exs + examples)

        results: list[TechStackSignal] = []

        # Add language signals
        for lang, (count, examples) in lang_signals.items():
            confidence = min(count / max(total * 0.3, 1), 1.0)
            results.append(TechStackSignal(
                name=lang,
                category="language",
                confidence=round(confidence, 3),
                file_count=count,
                evidence_files=tuple(examples[:3]),
            ))

        # Add config/framework signals
        for tech, (count, cat, examples) in config_signals.items():
            # Avoid duplicating a language already in ext results
            if not any(r.name == tech for r in results):
                results.append(TechStackSignal(
                    name=tech,
                    category=cat,
                    confidence=0.9 if count > 0 else 0.5,
                    file_count=count,
                    evidence_files=tuple(examples[:3]),
                ))

        # Add Python framework hints (high confidence — they appear in config content)
        for fw in framework_hints:
            if not any(r.name == fw for r in results):
                results.append(TechStackSignal(
                    name=fw,
                    category="framework",
                    confidence=0.85,
                    file_count=0,
                    evidence_files=(),
                ))

        # Sort by confidence desc, then file_count desc
        results.sort(key=lambda t: (-t.confidence, -t.file_count))
        return results[:15]  # cap at 15 signals

    def _map_directories(self, file_nodes: list[dict]) -> dict[str, str]:
        """Map top-level directories to semantic roles."""
        dir_files: dict[str, int] = defaultdict(int)
        for fn in file_nodes:
            path_str = fn.get("path", "")
            if not path_str:
                continue
            parts = Path(path_str).parts
            if len(parts) >= 2:
                top_dir = parts[0].lower()
                dir_files[top_dir] += 1

        result: dict[str, str] = {}
        for dir_name, file_count in dir_files.items():
            if file_count == 0:
                continue
            role = _DIR_ROLE_MAP.get(dir_name, "other")
            result[dir_name] = role

        return result

    def _compute_hotspots(self, file_nodes: list[dict]) -> list[ActivityHotspot]:
        """Identify the 5 most recently modified files/directories."""
        timestamped = []
        for fn in file_nodes:
            modified_str = fn.get("last_modified_at")
            if not modified_str:
                continue
            try:
                modified = datetime.fromisoformat(modified_str)
                if modified.tzinfo is None:
                    modified = modified.replace(tzinfo=timezone.utc)
                timestamped.append((modified, fn))
            except (ValueError, TypeError):
                continue

        if not timestamped:
            return []

        timestamped.sort(key=lambda x: x[0], reverse=True)
        newest = timestamped[0][0]
        oldest_cutoff = newest - __import__("datetime").timedelta(days=30)

        scores: list[ActivityHotspot] = []
        for modified, fn in timestamped[:20]:
            if modified < oldest_cutoff:
                break
            age_days = (newest - modified).total_seconds() / 86400.0
            score = max(0.0, 1.0 - (age_days / 30.0))
            path = fn.get("path", fn.get("name", ""))
            scores.append(ActivityHotspot(
                path=path,
                is_directory=fn.get("is_directory", False),
                activity_score=round(score, 3),
                last_modified_at=modified,
                modification_count=1,
            ))

        return scores[:5]

    def _classify_maturity(self, file_count: int, directory_count: int) -> ProjectMaturity:
        """Classify project maturity from file and directory counts."""
        if file_count < 20 or directory_count < 3:
            return ProjectMaturity.EARLY
        if file_count < 200:
            return ProjectMaturity.DEVELOPING
        return ProjectMaturity.MATURE

    def _infer_purpose(self, file_nodes: list[dict]) -> str | None:
        """Infer project purpose from README or pyproject.toml description.

        Reads the ``summary`` field (populated by the ingestion pipeline)
        from known documentation files. Returns the first 200 characters
        of meaningful content, or None if not available.
        """
        for fn in file_nodes:
            name_lower = fn.get("name", "").lower()
            if name_lower in _README_NAMES:
                summary = fn.get("summary", "") or ""
                if summary and len(summary) > 20:
                    # Strip markdown headings and return clean text
                    clean = re.sub(r"^#+\s+", "", summary, flags=re.MULTILINE)
                    clean = re.sub(r"\s+", " ", clean).strip()
                    return clean[:200] if clean else None

        # Fallback: check pyproject.toml description in summary
        for fn in file_nodes:
            if fn.get("name", "").lower() == "pyproject.toml":
                summary = fn.get("summary", "") or ""
                m = re.search(r'description\s*=\s*["\']([^"\']+)["\']', summary)
                if m:
                    return m.group(1)[:200]

        return None
