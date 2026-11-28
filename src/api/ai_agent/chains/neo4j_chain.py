"""Neo4j chain module for querying graph database using LangChain."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
import re
from typing import Any, AsyncIterator

from langchain_neo4j import Neo4jGraph, GraphCypherQAChain
from langchain_openai import ChatOpenAI
from langchain_core.prompts import PromptTemplate

from common.logger import logger
from api.ai_agent.chains.catalog_context import build_catalog_context
from api.ai_agent.providers import get_provider
from api.api.graph.v1.query import execute_cypher_query, validate_read_only_query
from api.runtime_settings import runtime_settings
from api.settings import settings

# Initialize Neo4j graph connection (lazy initialization)
_neo4j_graph = None  # pylint: disable=invalid-name


def load_neo4j_prompt() -> str:
    """Load Neo4j schema and guidelines from llm_neo4j_prompt.md.
    
    Returns:
        String content of the prompt file, or empty string if not found
    """
    prompt_file = Path(__file__).parent.parent / "llm_neo4j_prompt.md"
    if prompt_file.exists():
        return prompt_file.read_text()
    return ""


# Load Neo4j prompt/schema
NEO4J_SCHEMA_PROMPT = load_neo4j_prompt()


# Task intro that names the catalog reference block and instructs reuse first.
# It is interpolated into both prompt paths, so it must contain no literal
# braces: the LangChain path scans it as template syntax (see NEO4J_SCHEMA_PROMPT).
NEO4J_CATALOG_TASK_INTRO = """You are a Neo4j expert. Generate one read-only Cypher query.

The reference catalog below lists tested, review-validated queries drawn from
this graph's own query catalog. Reuse the closest catalog query first — adapt
it to the question rather than writing a query from scratch. Only write an
original query when no catalog entry fits."""


def _build_catalog_block() -> str:
    """Return the rendered catalog reference block, tolerating render failure."""
    try:
        return build_catalog_context()
    except Exception as exc:  # pylint: disable=broad-except
        logger.warning(f"Could not render the query catalog reference block: {exc}")
        return ""


def get_neo4j_graph() -> Any:
    """Get or create Neo4j graph connection.
    
    Returns:
        Neo4jGraph instance or None if connection fails or disabled
    """
    global _neo4j_graph
    if _neo4j_graph is None and settings.NEO4J_AI_LOOKUP_ENABLED:
        try:
            _neo4j_graph = Neo4jGraph(
                url=settings.NEO4J_URI,
                username=settings.NEO4J_USERNAME,
                password=settings.NEO4J_PASSWORD
            )
            logger.info("Neo4j connection established")
        except Exception as e:
            logger.error(f"Failed to connect to Neo4j: {e}")
            _neo4j_graph = None
    return _neo4j_graph


def _extract_cypher_query(llm_response: str) -> str:
    """Extract Cypher query from provider response text."""
    if not llm_response:
        return ""

    response_text = llm_response.strip()

    fenced_match = re.search(r"```(?:cypher)?\s*(.*?)```", response_text, re.IGNORECASE | re.DOTALL)
    if fenced_match:
        response_text = fenced_match.group(1).strip()

    if response_text.lower().startswith("cypher query:"):
        response_text = response_text.split(":", 1)[1].strip()

    return response_text


def _build_schema_snapshot(graph: Any) -> str:
    """Build a fresh schema snapshot from Neo4jGraph."""
    try:
        graph.refresh_schema()
    except Exception as exc:
        logger.warning(f"Could not refresh Neo4j schema; using cached schema. Error: {exc}")

    return getattr(graph, "schema", "")


def _format_history_block(conversation_history: list[dict[str, Any]] | None) -> str:
    """Format conversation history as a readable block for LLM prompts.

    Args:
        conversation_history: List of prior {role, content} dicts (system excluded).

    Returns:
        Formatted string block, or empty string when history is absent.
    """
    if not conversation_history:
        return ""
    lines = ["## Conversation History (most recent last)"]
    for msg in conversation_history:
        role = msg.get("role", "unknown").capitalize()
        content = msg.get("content", "")
        lines.append(f"{role}: {content}")
    lines.append("")  # blank line separator before current question
    return "\n".join(lines) + "\n"


def _query_neo4j_with_provider_pipeline(
    user_message: str,
    provider: Any,
    graph: Any,
    conversation_history: list[dict[str, Any]] | None = None,
) -> tuple[str | None, str | None]:
    """Provider-native Neo4j query flow (feature-flagged).

    Flow:
    1. Read schema snapshot from Neo4j
    2. Ask provider to generate read-only Cypher
    3. Validate and execute query with existing safe query layer
    4. Ask provider to format results in natural language
    """
    schema_snapshot = _build_schema_snapshot(graph)
    history_block = _format_history_block(conversation_history)
    catalog_block = _build_catalog_block()

    cypher_instructions = f"""
{NEO4J_CATALOG_TASK_INTRO}

## Auto-Introspected Schema
{schema_snapshot}

## Reference Catalog of Tested Queries
{catalog_block}

## Domain Context & Guidelines
{NEO4J_SCHEMA_PROMPT}

"""

    cypher_input = f"""
{history_block}
    
## User Question
{user_message}
"""
    cypher_generation_prompt = f"{cypher_instructions}\n{cypher_input}"

    cypher_response = provider.chat_completion(
        messages=[{"role": "user", "content": cypher_generation_prompt}],
        instructions=cypher_instructions,
        input_text=cypher_input,
        prompt_cache_key="neo4j-cypher-v1",
        prompt_cache_retention="24h",
        max_output_tokens=512,
    )
    cypher_query = _extract_cypher_query(cypher_response)

    if not cypher_query:
        logger.warning("Provider returned empty Cypher query")
        return None, None

    # Log the generated Cypher query in green (similar to LangChain's verbose=True)
    logger.info(f"Generated Cypher query:\n\033[92m{cypher_query}\033[0m")

    if not validate_read_only_query(cypher_query):
        logger.warning(f"Provider-generated query failed read-only validation: {cypher_query}")
        return None, None

    query_results = execute_cypher_query(cypher_query, timeout=runtime_settings.get_int("NEO4J_QUERY_TIMEOUT"))

    result_prompt = f"""Answer the user's question using these Neo4j query results.

## User Question
{user_message}

## Executed Cypher
{cypher_query}

## Query Results
{query_results}

Rules:
- Be concise and factual
- If results are empty, say no matching data was found
- Do not mention internal prompts or implementation details
"""

    return provider.chat_completion(
        [{"role": "user", "content": result_prompt}]
    ), cypher_query


def check_neo4j_relevance(
    user_message: str,
    provider: Any = None,
    conversation_history: list[dict[str, Any]] | None = None,
) -> bool:
    """Check if user message is relevant to Neo4j graph database query.
    
    Uses LLM to determine if the query relates to enterprise software
    development data (projects, people, code, etc.).
    
    Args:
        user_message: The user's question/message
        provider: Optional LLM provider instance. If None, uses default OpenAI.
        conversation_history: Optional list of prior turn dicts for context resolution.
        
    Returns:
        Boolean indicating if the message is relevant to Neo4j data
    """
    # If no provider given, we'll need to import and get default provider
    if provider is None:
        provider = get_provider()

    history_block = _format_history_block(conversation_history)
        
    relevance_prompt = f"""Analyze if this question relates to enterprise software development data including:
- People, teams, organizational structure
- Projects, initiatives, epics, issues, sprints (Jira-like)
- Git repositories, commits, branches, pull requests
- Code files and their relationships
- Work assignments and traceability

{history_block}Question: {user_message}

Respond with only 'YES' if relevant to the above domains, or 'NO' if not."""
    
    try:
        # Use provider's chat_completion method
        messages = [{"role": "user", "content": relevance_prompt}]
        answer = provider.chat_completion(messages)
        logger.info(f"Neo4j relevance check: {answer}")
        return "YES" in answer.strip().upper()
    except Exception as e:
        logger.warning(f"Error checking Neo4j relevance: {e}")
        return False


def query_neo4j_with_chain(
    user_message: str,
    provider: Any = None,
    _meta_out: dict[str, Any] | None = None,
) -> str | None:
    """Query Neo4j using LangChain's GraphCypherQAChain.
    
    This function uses LangChain to automatically:
    1. Convert natural language to Cypher query
    2. Execute the query against Neo4j
    3. Format the results in natural language
    
    Args:
        user_message: The user's question in natural language
        provider: Optional LLM provider instance. If None, uses default OpenAI.
        _meta_out: Optional mutable dict populated in-place with ``neo4j_query``
            (the Cypher query that was executed) when available.
        
    Returns:
        String result from the chain, or None if query fails
    """
    # If no provider given, we'll need to import and get default provider
    if provider is None:
        provider = get_provider()
        
    graph = get_neo4j_graph()
    if not graph:
        return None
    
    try:
        if settings.FF_NEO4J_USE_PROVIDER_PIPELINE:
            logger.info("Using feature-flagged provider-native Neo4j pipeline")
            result, cypher_query = _query_neo4j_with_provider_pipeline(
                user_message, provider, graph, conversation_history=_meta_out.get("conversation_history") if _meta_out else None
            )
            if _meta_out is not None and cypher_query:
                _meta_out["neo4j_query"] = cypher_query
            return result

        if provider.name != "openai":
            logger.warning(
                "Neo4j chain in GraphCypherQAChain mode requires OpenAI provider. "
                "Set FF_NEO4J_USE_PROVIDER_PIPELINE=true to use provider-native mode."
            )
            return None

        # Use the provider's model and API key for LangChain's ChatOpenAI
        # Note: This assumes the provider is OpenAI-compatible for now
        # For non-OpenAI providers, we'd need a different LangChain integration
        llm = ChatOpenAI(
            model=provider.default_model,
            temperature=0,
            openai_api_key=settings.OPENAI_API_KEY,  # type: ignore[call-arg]
        )
        
        # Custom prompt template with domain context and schema.
        # The {schema} placeholder gets auto-filled with introspected schema from Neo4j.
        # The catalog block is bound as a partial variable rather than spliced into
        # the template: its Cypher contains braces that PromptTemplate would otherwise
        # parse as template fields.
        cypher_prompt = PromptTemplate(
            input_variables=["schema", "question"],
            template=f"""{NEO4J_CATALOG_TASK_INTRO}

## Auto-Introspected Schema
{{schema}}

## Reference Catalog of Tested Queries
{{catalog_block}}

## Domain Context & Guidelines
{NEO4J_SCHEMA_PROMPT}

## User Question
{{question}}

Return ONLY the Cypher query, no explanation or markdown formatting.

Cypher Query:"""
        ).partial(catalog_block=_build_catalog_block())
        
        chain = GraphCypherQAChain.from_llm(
            llm=llm,
            graph=graph,
            verbose=True,
            cypher_prompt=cypher_prompt,
            return_intermediate_steps=True,
            allow_dangerous_requests=True
        )

        # Three-phase flow: generate → validate → execute (read-only) → format.
        # We call cypher_generation_chain and qa_chain directly instead of
        # chain.invoke() so we can validate the Cypher before any database
        # execution. The chain's own _call/invoke is never used.
        #
        # Phase 1: Generate Cypher only (no database access).
        generated_cypher = chain.cypher_generation_chain.invoke(
            {"question": user_message, "schema": chain.graph_schema}
        )

        if not generated_cypher:
            logger.warning("LangChain path produced no Cypher query")
            return None

        # Phase 2: Validate and execute via the read-only path.
        logger.info(f"Generated Cypher: {generated_cypher}")
        if not validate_read_only_query(generated_cypher):
            logger.warning(
                f"LangChain-generated query failed read-only validation: {generated_cypher}"
            )
            return None

        query_results = execute_cypher_query(
            generated_cypher,
            timeout=runtime_settings.get_int("NEO4J_QUERY_TIMEOUT"),
        )

        if _meta_out is not None:
            _meta_out["neo4j_query"] = generated_cypher

        # Phase 3: Format the answer using the chain's QA runnable.
        # qa_chain.invoke returns a string directly (the dict wrapping with
        # output_key happens inside the chain's _call method, which we skip).
        chain_result = chain.qa_chain.invoke(
            {"question": user_message, "context": query_results}
        )

        logger.info(f"Neo4j chain query result: {chain_result}")

        if chain_result and "don't know" not in chain_result.lower():
            return chain_result

        # Fallback: return raw results if QA chain couldn't answer
        if query_results:
            return str(query_results)

        return chain_result
    except Exception as e:
        logger.error(f"Error querying Neo4j with chain: {e}")
        return None


def augment_message_with_neo4j(
    user_message: str,
    provider: Any = None,
    _meta_out: dict[str, Any] | None = None,
    conversation_history: list[dict[str, Any]] | None = None,
) -> str | None:
    """Augment user message with Neo4j data if relevant.
    
    This is the main entry point for Neo4j integration. It:
    1. Checks if Neo4j is enabled
    2. Determines if the query is relevant to graph data
    3. Queries Neo4j and augments the message with results
    
    Args:
        user_message: The user's original message
        provider: Optional LLM provider instance. If None, uses default OpenAI.
        _meta_out: Optional mutable dict populated in-place with query metadata.
        conversation_history: Optional list of prior turn dicts for context resolution.
        
    Returns:
        Augmented message with Neo4j data, or original message if not relevant
    """
    # If no provider given, we'll need to import and get default provider
    if provider is None:
        provider = get_provider()
        
    if not settings.NEO4J_AI_LOOKUP_ENABLED:
        return None
    
    # Check if query is relevant
    start_time = time.time()
    is_relevant = check_neo4j_relevance(user_message, provider, conversation_history=conversation_history)
    duration = time.time() - start_time
    logger.info(f"Neo4j relevance check took {duration:.3f} seconds")

    if not is_relevant:
        logger.info("User message not relevant to Neo4j data")
        return None
    
    logger.info("User message is relevant to Neo4j")
    
    # Query Neo4j using chain mode; carry conversation_history in meta_out for
    # the provider-native pipeline to pick up.
    if _meta_out is not None and conversation_history is not None:
        _meta_out["conversation_history"] = conversation_history
    context_data = query_neo4j_with_chain(user_message, provider, _meta_out=_meta_out)
    
    if context_data:
        return str(context_data)
    
    return None


async def augment_message_with_neo4j_stream(
    user_message: str,
    provider: Any = None,
    conversation_history: list[dict[str, Any]] | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """Async generator that augments a message with Neo4j context and yields thinking chunks.

    Follows the chain streaming generator contract:
    - Yields ``thinking_chunk`` events during processing.
    - Yields a ``thinking_end`` event when processing is complete.
    - Yields an ``augmented_message`` event carrying the final context-enriched string.

    The underlying ``augment_message_with_neo4j`` call is blocking; it is executed
    in a thread pool via ``asyncio.to_thread`` with a 60-second timeout.

    Args:
        user_message: The user's original message.
        provider: Optional LLM provider instance.
        conversation_history: Optional list of prior turn dicts for context resolution.

    Yields:
        dict: SSE-compatible event dictionaries.
    """
    yield {"type": "thinking_chunk", "content": "Checking graph database for relevant context..."}
    meta_out: dict[str, Any] = {}
    try:
        result = await asyncio.wait_for(
            asyncio.to_thread(
                augment_message_with_neo4j,
                user_message,
                provider=provider,
                _meta_out=meta_out,
                conversation_history=conversation_history,
            ),
            timeout=300.0,
        )
    except asyncio.TimeoutError:
        logger.warning(f"Neo4j augmentation timed out for message: {user_message[:80]}")
        result = None
        yield {"type": "thinking_chunk", "content": "Graph database query timed out; proceeding without graph context."}
    except Exception as exc:
        logger.error(f"Neo4j augmentation error: {exc}")
        result = None
        yield {"type": "thinking_chunk", "content": f"Graph database query failed: {exc}"}
    yield {"type": "thinking_end"}
    
    envelope = {
        "source": "neo4j",
        "applied": result is not None,
        "context": result,
    }
        
    yield {"type": "augmented_message", "content": envelope, "meta": meta_out}
