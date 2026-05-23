"""
NeuronVault — Organization Intelligence Interfaces
===================================================
Domain-level Protocols for the workspace organization intelligence system.

All interfaces are structural Protocols — implementations require no inheritance.
Each interface is the contract between the application layer (use cases) and
the infrastructure layer (concrete implementations).

Design rationale:
    IWorkspaceAnalysisPipeline: top-level coordinator contract. Swapping from
        the current ANN-based approach to a future LLM-augmented approach
        requires only a new implementation — callers are unchanged.

    ISemanticGrouper: isolated grouping contract. The union-find ANN approach
        can be replaced by DBSCAN or community detection without touching
        scoring or recommendation code.

    IOrganizationScorer: pure scoring contract (no I/O). Implementations
        may add new sub-scores (e.g. "file age distribution") by extending
        the WorkspaceHealthScore model without changing the interface.

    IOrganizationRecommendationEngine: pure recommendation contract (no I/O).
        New recommendation types are added by implementing generate() to
        produce additional OrganizationRecommendation objects.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable
from uuid import UUID

if TYPE_CHECKING:
    from neuronvault.domain.models.organization import (
        DirectoryCoherence,
        DuplicateCluster,
        OrganizationRecommendation,
        SemanticGroup,
        WorkspaceFileInfo,
        WorkspaceHealthScore,
        WorkspaceOrganizationReport,
    )
    from neuronvault.domain.models.intelligence import NamingConvention


@runtime_checkable
class IWorkspaceAnalysisPipeline(Protocol):
    """Coordinates the full workspace organization analysis pipeline.

    This is the top-level contract for workspace intelligence — analogous to
    IntelligenceOrchestrator at the file level but operating across all files
    in the workspace simultaneously.

    Implementations must:
    - Be async-safe and stateless after construction.
    - Emit WorkspaceAnalysisStarted and WorkspaceAnalysisComplete events.
    - Cache the result in the workspace_organization_cache table.
    - Return a complete WorkspaceOrganizationReport on success.
    - Raise InsufficientEmbeddingsError if < min_embedded_files are embedded.
    """

    async def analyze(
        self,
        workspace_id: UUID,
        *,
        group_threshold: float = 0.65,
        min_embedded_files: int = 5,
        max_files: int = 500,
        force_refresh: bool = False,
    ) -> "WorkspaceOrganizationReport":
        """Run the full workspace organization analysis.

        Args:
            workspace_id:       Target workspace.
            group_threshold:    Cosine similarity threshold for grouping [0.50, 0.90].
            min_embedded_files: Minimum number of embedded files required.
            max_files:          Maximum number of files to analyse (sampling cap).
            force_refresh:      If True, bypass the analysis cache.

        Returns:
            WorkspaceOrganizationReport with full analysis results.

        Raises:
            NotFoundError:              If workspace does not exist.
            InsufficientEmbeddingsError: If < min_embedded_files are embedded.
        """
        ...


@runtime_checkable
class ISemanticGrouper(Protocol):
    """Groups workspace files by semantic proximity using the ANN graph.

    The grouper produces SemanticGroup objects by running a union-find
    algorithm over the mutual proximity graph derived from ANN search.

    Key contract guarantees:
    - DETERMINISM: same files + same threshold → same groups (groups are
      sorted by size desc, then by semantic_anchor UUID for stability).
    - COMPLETENESS: every file_id in ``files`` appears in exactly one group.
      Files with no close neighbors become singleton groups.
    - TRANSPARENCY: each group includes the effective group_threshold used.
    """

    async def group_files(
        self,
        workspace_id: UUID,
        files: "list[WorkspaceFileInfo]",
        *,
        group_threshold: float = 0.65,
    ) -> "list[SemanticGroup]":
        """Build semantic groups from the given file set.

        Args:
            workspace_id:    Workspace scope for vector store queries.
            files:           All files to group (must all be in the same workspace).
            group_threshold: Cosine similarity threshold for edge creation.

        Returns:
            list[SemanticGroup] — each file appears in exactly one group.
            Groups are sorted by size descending, then by semantic_anchor UUID.
        """
        ...


@runtime_checkable
class IOrganizationScorer(Protocol):
    """Computes a deterministic health score for a workspace.

    Pure computation — no I/O. All inputs are passed explicitly.
    Implementations are fully unit-testable with synthetic data.
    """

    def score(
        self,
        *,
        workspace_id: UUID,
        files: "list[WorkspaceFileInfo]",
        semantic_groups: "list[SemanticGroup]",
        directory_coherences: "list[DirectoryCoherence]",
        naming_conventions: "list[NamingConvention]",
    ) -> "WorkspaceHealthScore":
        """Compute the workspace organization health score.

        Args:
            workspace_id:          Workspace being scored.
            files:                 All WorkspaceFileInfo objects analysed.
            semantic_groups:       Output of ISemanticGrouper.group_files().
            directory_coherences:  Per-directory coherence analysis.
            naming_conventions:    Workspace naming conventions (from NamingAnalyzer).

        Returns:
            WorkspaceHealthScore with 4 sub-scores and overall score.
        """
        ...


@runtime_checkable
class IOrganizationRecommendationEngine(Protocol):
    """Generates prioritized organization recommendations from analysis outputs.

    Pure computation — no I/O. Deterministic: same inputs → same recommendations
    (recommendations are sorted by estimated_impact desc, then by priority).
    """

    def generate(
        self,
        *,
        workspace_id: UUID,
        files: "list[WorkspaceFileInfo]",
        semantic_groups: "list[SemanticGroup]",
        duplicate_clusters: "list[DuplicateCluster]",
        directory_coherences: "list[DirectoryCoherence]",
        health_score: "WorkspaceHealthScore",
        naming_conventions: "list[NamingConvention]",
    ) -> "list[OrganizationRecommendation]":
        """Generate all applicable organization recommendations.

        Args:
            workspace_id:          Workspace context.
            files:                 All analysed WorkspaceFileInfo objects.
            semantic_groups:       Grouper output.
            duplicate_clusters:    Detected duplicate clusters.
            directory_coherences:  Per-directory coherence results.
            health_score:          Computed health score (for impact estimation).
            naming_conventions:    Detected naming patterns.

        Returns:
            list[OrganizationRecommendation] sorted by estimated_impact desc.
            May be empty if the workspace is well-organized.
        """
        ...
