#!/usr/bin/env python3
"""Delete every node and relationship from the Neo4j database.

Deletes in batches so the transaction log does not grow without bound on a large
graph.  Uses plain Cypher rather than ``apoc.periodic.iterate`` so the script
works against any Neo4j instance, whether or not APOC is installed.

Usage (from workspace root)::

    PYTHONPATH=src python scripts/wipe_neo4j.py          # prompts for confirmation
    PYTHONPATH=src python scripts/wipe_neo4j.py --yes    # no prompt

Environment variables
---------------------
NEO4J_URI       Bolt URI.  Default: ``bolt://localhost:7687``.
NEO4J_USERNAME  Username.  Default: ``neo4j``.
NEO4J_PASSWORD  Password.  Default: ``password``.

Values are read from the project-root ``.env`` when it exists.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from neo4j import GraphDatabase

BATCH_SIZE = 10_000
_PROJECT_ROOT = Path(__file__).resolve().parent.parent


def wipe(uri: str, user: str, password: str) -> int:
    """Delete all nodes and relationships, returning the number of nodes deleted."""
    driver = GraphDatabase.driver(uri, auth=(user, password))
    deleted_total = 0
    try:
        with driver.session() as session:
            while True:
                result = session.run(
                    "MATCH (n) WITH n LIMIT $batch DETACH DELETE n RETURN count(*) AS deleted",
                    batch=BATCH_SIZE,
                )
                record = result.single()
                deleted = int(record["deleted"]) if record else 0
                if deleted == 0:
                    break
                deleted_total += deleted
                print(f"  deleted {deleted_total} nodes...")
    finally:
        driver.close()
    return deleted_total


def main() -> int:
    """Prompt for confirmation and wipe the database."""
    load_dotenv(_PROJECT_ROOT / ".env")

    uri = os.getenv("NEO4J_URI", "bolt://localhost:7687")
    user = os.getenv("NEO4J_USERNAME", "neo4j")
    password = os.getenv("NEO4J_PASSWORD", "password")

    if "--yes" not in sys.argv:
        print("WARNING: this deletes every node and relationship in Neo4j.")
        print("This cannot be undone.")
        if input("Type 'DELETE' to confirm: ") != "DELETE":
            print("Aborted.")
            return 1

    print(f"Connecting to Neo4j at {uri}...")
    try:
        deleted_total = wipe(uri, user, password)
    except Exception as exc:  # pylint: disable=broad-except
        print(f"Error: {exc}")
        return 1

    print(f"Neo4j wiped: {deleted_total} nodes deleted.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
