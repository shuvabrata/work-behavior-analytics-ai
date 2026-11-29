"""FastAPI router for Graph API v1 - Cypher query execution endpoints."""

import asyncio

from fastapi import APIRouter, HTTPException, Query
from pydantic import ValidationError

from domain.collaboration.config import CollaborationNetworkConfig
from domain.collaboration.errors import CollaborationDataUnavailable
from domain.person_network_url import (
    DEFAULT_MAX_COLLABORATORS,
    MAX_MAX_COLLABORATORS,
    MIN_MAX_COLLABORATORS,
)
from common.logger import logger
from .model import (
    CollaborationExplainResponse,
    CollaborationNetworkResponse,
    EgoNetworkResponse,
    GraphExecuteRequest,
    GraphResponse,
    NodeExpansionRequest,
    NodeExpansionResponse
    )
from . import service

router = APIRouter(prefix="/graph", tags=["graph"])


@router.post("/execute", response_model=GraphResponse)
async def execute_graph(request: GraphExecuteRequest) -> GraphResponse:
    """
    Execute either a raw Cypher query or a YAML catalog query.

    Raw execution uses `source="raw"` with `query`. Catalog execution uses
    `source="catalog"` with `catalog_id`, an explicit `view`, and any declared
    Neo4j parameters.
    """
    try:
        logger.info(
            "Received graph execute request: "
            f"source={request.source} catalog_id={request.catalog_id} view={request.view}"
        )
        response = await asyncio.to_thread(service.execute_graph_request, request)
        logger.info(
            "Graph execute request completed. "
            f"isGraph={response.isGraph}, nodes={len(response.nodes)}, "
            f"rels={len(response.relationships)}, resultCount={response.resultCount}"
        )
        return response

    except service.CatalogQueryNotFoundError as e:
        logger.warning(f"Catalog query not found: {e}")
        raise HTTPException(
            status_code=404,
            detail={
                "error": "Catalog query not found",
                "message": str(e),
                "catalog_id": request.catalog_id,
            },
        ) from e

    except ValueError as e:
        logger.warning(f"Graph execute validation error: {e}")
        raise HTTPException(
            status_code=400,
            detail={
                "error": "Query validation failed",
                "message": str(e),
                "source": request.source,
                "catalog_id": request.catalog_id,
                "query": request.query[:200] if request.query else None,
            },
        ) from e

    except RuntimeError as e:
        logger.error(f"Graph execute runtime error: {e}")
        raise HTTPException(
            status_code=500,
            detail={
                "error": "Query execution failed",
                "message": str(e),
                "hint": "Check Neo4j connection and query syntax",
            },
        ) from e

    except Exception as e:
        logger.error(f"Unexpected error executing graph request: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={
                "error": "Internal server error",
                "message": "An unexpected error occurred while processing your graph request",
            },
        ) from e


@router.post("/expand", response_model=NodeExpansionResponse)
async def expand_node(request: NodeExpansionRequest) -> NodeExpansionResponse:
    """
    Expand a node to retrieve connected neighbors (nodes and relationships).
    
    This endpoint allows progressive graph exploration by expanding a single
    node to show its connected neighbors. Supports:
    - Direction filtering (incoming, outgoing, or both)
    - Relationship type filtering
    - Pagination (limit and offset)
    - Deduplication (exclude already loaded nodes)
    
    **Use Cases**:
    - Click a node to see what it connects to
    - Progressive graph drilling and exploration
    - Load large graphs incrementally
    
    **Examples**:
    - Expand both directions: `{"node_id": "123", "direction": "both", "limit": 50}`
    - Expand with filter: `{"node_id": "123", "relationship_types": ["WORKS_ON"], "limit": 25}`
    - Paginate results: `{"node_id": "123", "limit": 50, "offset": 50}`
    
    Args:
        request: NodeExpansionRequest with node_id, direction, filters, and pagination
        
    Returns:
        NodeExpansionResponse with connected nodes, relationships, and pagination metadata
        
    Raises:
        HTTPException 400: If node_id is invalid or parameters are malformed
        HTTPException 404: If node not found
        HTTPException 500: If Neo4j execution fails
    """
    try:
        logger.info(f"Expanding node {request.node_id} with direction={request.direction}, "
                   f"limit={request.limit}, offset={request.offset}")
        
        response = await asyncio.to_thread(
            service.expand_node,
            node_id=request.node_id,
            direction=request.direction,
            relationship_types=request.relationship_types,
            limit=request.limit,
            offset=request.offset,
            exclude_node_ids=request.exclude_node_ids,
        )
        
        # Log expansion results
        logger.info(f"Node expanded successfully. nodes={len(response.nodes)}, "
                   f"relationships={len(response.relationships)}, "
                   f"total={getattr(response.pagination, 'total', 0)}, "
                   f"has_more={getattr(response.pagination, 'has_more', False)}")
        
        return response
        
    except ValueError as e:
        # Node not found or invalid parameters
        logger.warning(f"Node expansion validation error: {e}")
        
        # Check if it's a "not found" error
        if "not found" in str(e).lower():
            raise HTTPException(
                status_code=404,
                detail={
                    "error": "Node not found",
                    "message": str(e),
                    "node_id": request.node_id
                }
            ) from e
        raise HTTPException(
            status_code=400,
            detail={
                "error": "Invalid request",
                "message": str(e),
                "node_id": request.node_id
            }
        ) from e
        
    except RuntimeError as e:
        # Neo4j execution errors
        logger.error(f"Node expansion execution error: {e}")
        raise HTTPException(
            status_code=500,
            detail={
                "error": "Expansion failed",
                "message": str(e),
                "hint": "Check Neo4j connection and query syntax"
            }
        ) from e
        
    except Exception as e:
        # Unexpected errors
        logger.error(f"Unexpected error expanding node: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={
                "error": "Internal server error",
                "message": "An unexpected error occurred while expanding the node"
            }
        ) from e


@router.get("/collaboration-network", response_model=CollaborationNetworkResponse)
async def get_collaboration_network(
    layers: str | None = Query(default=None, description="Comma-separated collaboration layers"),
    lookback_days: int = Query(default=90, ge=1, le=365),
    min_pair_score: float = Query(default=1.0, ge=0),
    top_n_edges_per_node: int = Query(default=0, ge=0, le=200),
    ensure_min_connection: bool = Query(default=True),
    community_gap_x: float = Query(default=6000.0, ge=200, le=10000),
    community_gap_y: float = Query(default=4000.0, ge=200, le=10000),
    exclude_bots: bool = Query(default=True),
    exclude_suffixes: str | None = Query(default=None, description="Comma-separated file suffixes to ignore"),
    w_reporter_assignee: float = Query(default=2.0, ge=0),
    w_pr_reviews: float = Query(default=3.0, ge=0),
    w_shared_file_commits: float = Query(default=5.0, ge=0),
    w_sprint_coworkers: float = Query(default=2.0, ge=0),
    w_explicit_review_requests: float = Query(default=2.0, ge=0),
    w_epic_overlap: float = Query(default=1.0, ge=0),
    w_confluence_co_authorship: float = Query(default=3.0, ge=0),
    w_confluence_comment_engagement: float = Query(default=2.0, ge=0),
    w_confluence_co_commenters: float = Query(default=1.0, ge=0),
    w_confluence_mentions: float = Query(default=2.0, ge=0),
    w_github_pr_comment_engagement: float = Query(default=3.0, ge=0),
    w_github_pr_co_commenters: float = Query(default=2.0, ge=0),
    w_github_issue_comment_engagement: float = Query(default=3.0, ge=0),
    w_github_issue_co_commenters: float = Query(default=2.0, ge=0),
    w_jira_issue_comment_engagement: float = Query(default=3.0, ge=0),
    w_jira_issue_co_commenters: float = Query(default=2.0, ge=0),
    w_jira_epic_initiative_comment_engagement: float = Query(default=2.0, ge=0),
    w_jira_epic_initiative_co_commenters: float = Query(default=1.0, ge=0),
) -> CollaborationNetworkResponse:
    """
    Build and return a collaboration network with Louvain community detection.

    This endpoint runs the 18-block collaboration score Cypher query (last 90 days),
    feeds the results through NetworkX + python-louvain community detection, and
    returns Cytoscape-ready elements enriched with:
    - **community** (int): Louvain community ID — maps to a colour class in the stylesheet
    - **hub_score** (float): Weighted degree — maps to node size in the stylesheet
    - **weight** (float): Collaboration score on edges — maps to line thickness

    Also returns summary statistics (nodes, pairs, communities, modularity score) for
    the UI banner or debugging.

    Returns:
        CollaborationNetworkResponse with elements and summary stats

    Raises:
        HTTPException 404: If query returns no collaboration data
        HTTPException 500: If Neo4j execution or community detection fails
    """
    try:
        logger.info("Collaboration network request received.")
        config = CollaborationNetworkConfig.from_query_values(
            {
                "layers": layers,
                "lookback_days": lookback_days,
                "min_pair_score": min_pair_score,
                "top_n_edges_per_node": top_n_edges_per_node,
                "ensure_min_connection": ensure_min_connection,
                "community_gap_x": community_gap_x,
                "community_gap_y": community_gap_y,
                "exclude_bots": exclude_bots,
                "exclude_suffixes": exclude_suffixes,
                "w_reporter_assignee": w_reporter_assignee,
                "w_pr_reviews": w_pr_reviews,
                "w_shared_file_commits": w_shared_file_commits,
                "w_sprint_coworkers": w_sprint_coworkers,
                "w_explicit_review_requests": w_explicit_review_requests,
                "w_epic_overlap": w_epic_overlap,
                "w_confluence_co_authorship": w_confluence_co_authorship,
                "w_confluence_comment_engagement": w_confluence_comment_engagement,
                "w_confluence_co_commenters": w_confluence_co_commenters,
                "w_confluence_mentions": w_confluence_mentions,
                "w_github_pr_comment_engagement": w_github_pr_comment_engagement,
                "w_github_pr_co_commenters": w_github_pr_co_commenters,
                "w_github_issue_comment_engagement": w_github_issue_comment_engagement,
                "w_github_issue_co_commenters": w_github_issue_co_commenters,
                "w_jira_issue_comment_engagement": w_jira_issue_comment_engagement,
                "w_jira_issue_co_commenters": w_jira_issue_co_commenters,
                "w_jira_epic_initiative_comment_engagement": w_jira_epic_initiative_comment_engagement,
                "w_jira_epic_initiative_co_commenters": w_jira_epic_initiative_co_commenters,
            }
        )
        response = await asyncio.to_thread(service.get_collaboration_network, config=config)
        logger.info(
            f"Collaboration network built: people={response.num_people}, "
            f"pairs={response.num_pairs}, communities={response.num_communities}, "
            f"modularity={response.modularity}"
        )
        return response

    except ValidationError as e:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "Invalid collaboration configuration",
                "message": str(e),
            },
        ) from e

    except CollaborationDataUnavailable as e:
        raise HTTPException(
            status_code=404,
            detail={
                "error": "No collaboration data",
                "message": str(e),
                "hint": "Check that the 90-day window contains activity in Neo4j.",
            },
        ) from e

    except ValueError as e:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "Invalid collaboration configuration",
                "message": str(e),
            },
        ) from e

    except RuntimeError as e:
        logger.error(f"Collaboration network execution error: {e}")
        raise HTTPException(
            status_code=500,
            detail={
                "error": "Execution failed",
                "message": str(e),
                "hint": "Check Neo4j connection.",
            },
        ) from e

    except Exception as e:
        logger.error(f"Unexpected error building collaboration network: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={
                "error": "Internal server error",
                "message": "An unexpected error occurred while building the collaboration network.",
            },
        ) from e


@router.get("/collaboration-network/ego", response_model=EgoNetworkResponse)
async def get_ego_collaboration_network(
    person: str = Query(..., description="Focus Person wba_id"),
    layers: str | None = Query(default=None, description="Comma-separated collaboration layers"),
    max_collaborators: int | None = Query(
        default=DEFAULT_MAX_COLLABORATORS,
        ge=MIN_MAX_COLLABORATORS,
        le=MAX_MAX_COLLABORATORS,
    ),
    lookback_days: int = Query(default=90, ge=1, le=365),
    min_pair_score: float = Query(default=1.0, ge=0),
    exclude_bots: bool = Query(default=True),
    exclude_suffixes: str | None = Query(default=None, description="Comma-separated file suffixes to ignore"),
    w_reporter_assignee: float = Query(default=2.0, ge=0),
    w_pr_reviews: float = Query(default=3.0, ge=0),
    w_shared_file_commits: float = Query(default=5.0, ge=0),
    w_sprint_coworkers: float = Query(default=2.0, ge=0),
    w_explicit_review_requests: float = Query(default=2.0, ge=0),
    w_epic_overlap: float = Query(default=1.0, ge=0),
    w_confluence_co_authorship: float = Query(default=3.0, ge=0),
    w_confluence_comment_engagement: float = Query(default=2.0, ge=0),
    w_confluence_co_commenters: float = Query(default=1.0, ge=0),
    w_confluence_mentions: float = Query(default=2.0, ge=0),
    w_github_pr_comment_engagement: float = Query(default=3.0, ge=0),
    w_github_pr_co_commenters: float = Query(default=2.0, ge=0),
    w_github_issue_comment_engagement: float = Query(default=3.0, ge=0),
    w_github_issue_co_commenters: float = Query(default=2.0, ge=0),
    w_jira_issue_comment_engagement: float = Query(default=3.0, ge=0),
    w_jira_issue_co_commenters: float = Query(default=2.0, ge=0),
    w_jira_epic_initiative_comment_engagement: float = Query(default=2.0, ge=0),
    w_jira_epic_initiative_co_commenters: float = Query(default=1.0, ge=0),
) -> EgoNetworkResponse:
    """
    Build a per-person (ego) collaboration network: a pure star around one Person.

    Only edges incident to ``person`` are drawn, so the result answers "who does
    this person work with, and how closely?" — the org-wide view answers a
    different question. ``normalized_weight`` is re-scaled over the focus
    person's full collaborator set (before any cap), so the closest collaborator
    is always 100 regardless of the active threshold or cap. ``hub_score`` is
    deliberately absent: weighted degree over the whole org graph is meaningless
    in a star where every spoke holds exactly one edge.

    Args:
        person: wba_id of the Person at the centre of the star.

    Returns:
        EgoNetworkResponse with elements, focus identity and collaborator counts

    Raises:
        HTTPException 400: If the configuration or focus id is invalid
        HTTPException 404: If the query returns no collaborations for the person
        HTTPException 500: If Neo4j execution fails
    """
    try:
        logger.info(f"Ego collaboration network request received for {person}.")
        config = CollaborationNetworkConfig.from_query_values(
            {
                "layers": layers,
                "lookback_days": lookback_days,
                "min_pair_score": min_pair_score,
                "exclude_bots": exclude_bots,
                "exclude_suffixes": exclude_suffixes,
                "w_reporter_assignee": w_reporter_assignee,
                "w_pr_reviews": w_pr_reviews,
                "w_shared_file_commits": w_shared_file_commits,
                "w_sprint_coworkers": w_sprint_coworkers,
                "w_explicit_review_requests": w_explicit_review_requests,
                "w_epic_overlap": w_epic_overlap,
                "w_confluence_co_authorship": w_confluence_co_authorship,
                "w_confluence_comment_engagement": w_confluence_comment_engagement,
                "w_confluence_co_commenters": w_confluence_co_commenters,
                "w_confluence_mentions": w_confluence_mentions,
                "w_github_pr_comment_engagement": w_github_pr_comment_engagement,
                "w_github_pr_co_commenters": w_github_pr_co_commenters,
                "w_github_issue_comment_engagement": w_github_issue_comment_engagement,
                "w_github_issue_co_commenters": w_github_issue_co_commenters,
                "w_jira_issue_comment_engagement": w_jira_issue_comment_engagement,
                "w_jira_issue_co_commenters": w_jira_issue_co_commenters,
                "w_jira_epic_initiative_comment_engagement": w_jira_epic_initiative_comment_engagement,
                "w_jira_epic_initiative_co_commenters": w_jira_epic_initiative_co_commenters,
            }
        )
        response = await asyncio.to_thread(
            service.get_ego_network, person, config, max_collaborators
        )
        logger.info(
            f"Ego network built for {person}: total={response.total_collaborators}, "
            f"shown={response.shown_collaborators}"
        )
        return response

    except ValidationError as e:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "Invalid collaboration configuration",
                "message": str(e),
            },
        ) from e

    except CollaborationDataUnavailable as e:
        raise HTTPException(
            status_code=404,
            detail={
                "error": "No collaboration data",
                "message": str(e),
                "hint": "Check the person id and that the lookback window contains activity.",
            },
        ) from e

    except ValueError as e:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "Invalid focus person",
                "message": str(e),
            },
        ) from e

    except RuntimeError as e:
        logger.error(f"Ego collaboration network execution error: {e}")
        raise HTTPException(
            status_code=500,
            detail={
                "error": "Execution failed",
                "message": str(e),
                "hint": "Check Neo4j connection.",
            },
        ) from e

    except Exception as e:
        logger.error(f"Unexpected error building ego collaboration network: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={
                "error": "Internal server error",
                "message": "An unexpected error occurred while building the ego collaboration network.",
            },
        ) from e


@router.get("/collaboration-network/explain", response_model=CollaborationExplainResponse)
async def get_collaboration_explain(
    person_a: str = Query(..., description="wba_id of one Person in the pair"),
    person_b: str = Query(..., description="wba_id of the other Person in the pair"),
    layers: str | None = Query(default=None, description="Comma-separated collaboration layers"),
    lookback_days: int = Query(default=90, ge=1, le=365),
    min_pair_score: float = Query(default=1.0, ge=0),
    exclude_bots: bool = Query(default=True),
    exclude_suffixes: str | None = Query(default=None, description="Comma-separated file suffixes to ignore"),
    artifact_limit: int = Query(default=25, ge=0, le=200),
    w_reporter_assignee: float = Query(default=2.0, ge=0),
    w_pr_reviews: float = Query(default=3.0, ge=0),
    w_shared_file_commits: float = Query(default=5.0, ge=0),
    w_sprint_coworkers: float = Query(default=2.0, ge=0),
    w_explicit_review_requests: float = Query(default=2.0, ge=0),
    w_epic_overlap: float = Query(default=1.0, ge=0),
    w_confluence_co_authorship: float = Query(default=3.0, ge=0),
    w_confluence_comment_engagement: float = Query(default=2.0, ge=0),
    w_confluence_co_commenters: float = Query(default=1.0, ge=0),
    w_confluence_mentions: float = Query(default=2.0, ge=0),
    w_github_pr_comment_engagement: float = Query(default=3.0, ge=0),
    w_github_pr_co_commenters: float = Query(default=2.0, ge=0),
    w_github_issue_comment_engagement: float = Query(default=3.0, ge=0),
    w_github_issue_co_commenters: float = Query(default=2.0, ge=0),
    w_jira_issue_comment_engagement: float = Query(default=3.0, ge=0),
    w_jira_issue_co_commenters: float = Query(default=2.0, ge=0),
    w_jira_epic_initiative_comment_engagement: float = Query(default=2.0, ge=0),
    w_jira_epic_initiative_co_commenters: float = Query(default=1.0, ge=0),
) -> CollaborationExplainResponse:
    """
    Return the full derivation of one collaboration pair's weight.

    Runs ``collaboration_explain.cypher`` for ``person_a``/``person_b`` and
    returns, per layer, the raw evidence count, the de-duplicated artifacts that
    produced it, and the layer's contribution to the pair's total weight. All 18
    layers are always present, including zero-count and disabled ones.

    ``min_pair_score`` and ``exclude_bots`` are **accepted and reported but never
    bound**: they are declared so the caller's values reach the response's
    ``gates`` block, but they do not narrow the pair (decision 9). ``focus_id``,
    the org-topology knobs and ``max_collaborators`` are not part of this
    endpoint's surface at all.

    Returns:
        CollaborationExplainResponse with the per-layer breakdown and gates

    Raises:
        HTTPException 400: If the configuration is invalid
        HTTPException 404: If the pair has no evidence at all
        HTTPException 500: If Neo4j execution fails
    """
    try:
        logger.info(f"Collaboration explain request received for {person_a} / {person_b}.")
        config = CollaborationNetworkConfig.from_query_values(
            {
                "layers": layers,
                "lookback_days": lookback_days,
                "min_pair_score": min_pair_score,
                "exclude_bots": exclude_bots,
                "exclude_suffixes": exclude_suffixes,
                "w_reporter_assignee": w_reporter_assignee,
                "w_pr_reviews": w_pr_reviews,
                "w_shared_file_commits": w_shared_file_commits,
                "w_sprint_coworkers": w_sprint_coworkers,
                "w_explicit_review_requests": w_explicit_review_requests,
                "w_epic_overlap": w_epic_overlap,
                "w_confluence_co_authorship": w_confluence_co_authorship,
                "w_confluence_comment_engagement": w_confluence_comment_engagement,
                "w_confluence_co_commenters": w_confluence_co_commenters,
                "w_confluence_mentions": w_confluence_mentions,
                "w_github_pr_comment_engagement": w_github_pr_comment_engagement,
                "w_github_pr_co_commenters": w_github_pr_co_commenters,
                "w_github_issue_comment_engagement": w_github_issue_comment_engagement,
                "w_github_issue_co_commenters": w_github_issue_co_commenters,
                "w_jira_issue_comment_engagement": w_jira_issue_comment_engagement,
                "w_jira_issue_co_commenters": w_jira_issue_co_commenters,
                "w_jira_epic_initiative_comment_engagement": w_jira_epic_initiative_comment_engagement,
                "w_jira_epic_initiative_co_commenters": w_jira_epic_initiative_co_commenters,
            }
        )
        response = await asyncio.to_thread(
            service.get_collaboration_explain, person_a, person_b, config, artifact_limit
        )
        logger.info(
            f"Explain built for {person_a} / {person_b}: total_weight={response.total_weight}"
        )
        return response

    except ValidationError as e:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "Invalid collaboration configuration",
                "message": str(e),
            },
        ) from e

    except CollaborationDataUnavailable as e:
        raise HTTPException(
            status_code=404,
            detail={
                "error": "No collaboration data",
                "message": str(e),
                "hint": "Check the pair ids and that the lookback window contains activity.",
            },
        ) from e

    except ValueError as e:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "Invalid collaboration configuration",
                "message": str(e),
            },
        ) from e

    except RuntimeError as e:
        logger.error(f"Collaboration explain execution error: {e}")
        raise HTTPException(
            status_code=500,
            detail={
                "error": "Execution failed",
                "message": str(e),
                "hint": "Check Neo4j connection.",
            },
        ) from e

    except Exception as e:
        logger.error(f"Unexpected error explaining collaboration edge: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={
                "error": "Internal server error",
                "message": "An unexpected error occurred while explaining the collaboration edge.",
            },
        ) from e


@router.get("/health")
async def health_check() -> dict[str, str]:
    """
    Health check endpoint to verify Neo4j connectivity.
    
    Returns:
        dict: Status information including Neo4j connection state
    """
    # Try to execute a simple query to verify connectivity
    try:
        test_query = "RETURN 1 as test"
        response = await asyncio.to_thread(service.execute_and_format_query, test_query)
        
        return {
            "status": "healthy",
            "neo4j": "connected",
            "message": "Graph API is operational"
        }
        
    except Exception as e:
        logger.error(f"Health check failed: {e}")
        raise HTTPException(
            status_code=503,
            detail={
                "status": "unhealthy",
                "neo4j": "disconnected",
                "message": str(e)
            }
        ) from e
