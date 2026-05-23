"""
NeuronVault — Intelligence Application DTOs
=============================================
Data Transfer Objects for the intelligence layer API boundary.

These DTOs translate domain models to serialisable structures that the
API schema layer can consume.  They are the only objects that cross the
application → interface boundary.

Design rules:
- DTOs are plain dataclasses — no domain logic.
- ``from_domain`` class methods do the domain → DTO translation.
- All fields are JSON-serialisable primitives or nested DTOs.
- Confidence values are rounded to 4 decimal places for clean API output.
"""

from __future__ import annotations

import dataclasses
from typing import Any
from uuid import UUID


@dataclasses.dataclass
class SemanticNeighborDTO:
    file_id: str
    file_name: str
    file_path: str
    similarity_score: float
    retrieval_source: str
    neighbor_rank: int

    @classmethod
    def from_domain(cls, neighbor: Any) -> "SemanticNeighborDTO":
        return cls(
            file_id=str(neighbor.file_id),
            file_name=neighbor.file_name,
            file_path=neighbor.file_path,
            similarity_score=round(neighbor.similarity_score, 4),
            retrieval_source=neighbor.retrieval_source,
            neighbor_rank=neighbor.neighbor_rank,
        )


@dataclasses.dataclass
class NamingConventionDTO:
    style: str
    confidence: float
    examples: list[str]
    sample_size: int
    category_scope: str

    @classmethod
    def from_domain(cls, conv: Any) -> "NamingConventionDTO":
        return cls(
            style=conv.style,
            confidence=round(conv.confidence, 4),
            examples=list(conv.examples),
            sample_size=conv.sample_size,
            category_scope=conv.category_scope,
        )


@dataclasses.dataclass
class DuplicateSignalDTO:
    file_id: str
    file_name: str
    file_path: str
    similarity_score: float
    signal_type: str

    @classmethod
    def from_domain(cls, signal: Any) -> "DuplicateSignalDTO":
        return cls(
            file_id=str(signal.file_id),
            file_name=signal.file_name,
            file_path=signal.file_path,
            similarity_score=round(signal.similarity_score, 4),
            signal_type=signal.signal_type,
        )


@dataclasses.dataclass
class RenameScoreBreakdownDTO:
    convention_score: float
    convention_weight: float
    neighbor_score: float
    neighbor_weight: float
    content_score: float
    content_weight: float
    total: float

    @classmethod
    def from_domain(cls, bd: Any) -> "RenameScoreBreakdownDTO":
        return cls(
            convention_score=round(bd.convention_score, 4),
            convention_weight=bd.convention_weight,
            neighbor_score=round(bd.neighbor_score, 4),
            neighbor_weight=bd.neighbor_weight,
            content_score=round(bd.content_score, 4),
            content_weight=bd.content_weight,
            total=round(bd.total, 4),
        )


@dataclasses.dataclass
class RenameSuggestionDTO:
    candidate_name: str
    full_name: str
    confidence: float
    signal_sources: list[str]
    reasoning: str
    score_breakdown: RenameScoreBreakdownDTO
    convention_matched: str | None
    influencing_neighbors: list[str]

    @classmethod
    def from_domain(cls, suggestion: Any) -> "RenameSuggestionDTO":
        return cls(
            candidate_name=suggestion.candidate_name,
            full_name=suggestion.full_name,
            confidence=round(suggestion.confidence, 4),
            signal_sources=list(suggestion.signal_sources),
            reasoning=suggestion.reasoning,
            score_breakdown=RenameScoreBreakdownDTO.from_domain(
                suggestion.score_breakdown
            ),
            convention_matched=suggestion.convention_matched,
            influencing_neighbors=list(suggestion.influencing_neighbors),
        )


@dataclasses.dataclass
class FileIntelligenceContextDTO:
    file_id: str
    workspace_id: str
    file_name: str
    file_path: str
    name_stem: str
    name_extension: str
    category: str
    representative_chunks: list[str]
    semantic_neighbors: list[SemanticNeighborDTO]
    naming_conventions: list[NamingConventionDTO]
    duplicate_signals: list[DuplicateSignalDTO]
    context_quality_score: float
    semantic_available: bool

    @classmethod
    def from_domain(cls, ctx: Any) -> "FileIntelligenceContextDTO":
        return cls(
            file_id=str(ctx.file_id),
            workspace_id=str(ctx.workspace_id),
            file_name=ctx.file_name,
            file_path=ctx.file_path,
            name_stem=ctx.name_stem,
            name_extension=ctx.name_extension,
            category=ctx.category,
            representative_chunks=list(ctx.representative_chunks),
            semantic_neighbors=[
                SemanticNeighborDTO.from_domain(n) for n in ctx.semantic_neighbors
            ],
            naming_conventions=[
                NamingConventionDTO.from_domain(c) for c in ctx.naming_conventions
            ],
            duplicate_signals=[
                DuplicateSignalDTO.from_domain(s) for s in ctx.duplicate_signals
            ],
            context_quality_score=round(ctx.context_quality_score, 4),
            semantic_available=ctx.semantic_available,
        )


@dataclasses.dataclass
class FileIntelligenceDTO:
    context: FileIntelligenceContextDTO
    rename_suggestions: list[RenameSuggestionDTO]
    analysis_time_ms: float

    @classmethod
    def from_domain(cls, result: Any) -> "FileIntelligenceDTO":
        return cls(
            context=FileIntelligenceContextDTO.from_domain(result.context),
            rename_suggestions=[
                RenameSuggestionDTO.from_domain(s) for s in result.rename_suggestions
            ],
            analysis_time_ms=result.analysis_time_ms,
        )


@dataclasses.dataclass
class WorkspaceConventionsDTO:
    workspace_id: str
    total_files_sampled: int
    dominant_style: str
    dominant_confidence: float
    style_breakdown: dict[str, float]
    inconsistent_files: list[str]
    analysis_time_ms: float

    @classmethod
    def from_domain(cls, summary: Any) -> "WorkspaceConventionsDTO":
        return cls(
            workspace_id=str(summary.workspace_id),
            total_files_sampled=summary.total_files_sampled,
            dominant_style=summary.dominant_style,
            dominant_confidence=round(summary.dominant_confidence, 4),
            style_breakdown={k: round(v, 4) for k, v in summary.style_breakdown.items()},
            inconsistent_files=list(summary.inconsistent_files),
            analysis_time_ms=summary.analysis_time_ms,
        )
