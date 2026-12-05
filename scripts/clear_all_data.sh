#!/bin/bash
# Reset every data store to an empty state.
#
# Clears, in order:
#   1. Neo4j          — all nodes and relationships
#   2. PostgreSQL     — activity_actions, activity_events, producer_sync_state
#   3. RabbitMQ       — all queued messages
#   4. Elasticsearch  — all managed indexes, deleted and recreated empty
#
# Usage:
#   ./scripts/clear_all_data.sh          # Neo4j wipe prompts for confirmation
#   ./scripts/clear_all_data.sh --yes    # no prompt

set -euo pipefail

SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
PROJECT_ROOT="$( cd "$SCRIPT_DIR/.." && pwd )"

# Clear Neo4j (all nodes and relationships)
echo "Clearing Neo4j..."
cd "$PROJECT_ROOT"
python3 scripts/wipe_neo4j.py "$@"
echo "Neo4j cleared."

# Clear PostgreSQL tables (producer_sync_state, activity_events, activity_actions)
echo "Clearing PostgreSQL tables..."
docker compose -f "$PROJECT_ROOT/docker-compose.yml" exec -T postgres \
  psql -U "${POSTGRES_USER:-postgres}" -d "${POSTGRES_DB:-postgres}" \
  -c "TRUNCATE activity_actions, activity_events, producer_sync_state;"
echo "PostgreSQL tables cleared."

# Flush RabbitMQ queues
echo "Flushing RabbitMQ queues..."
bash "$SCRIPT_DIR/flush_rabbitmq_queues.sh"
echo "RabbitMQ queues flushed."

# Clear all Elasticsearch documents (delete and recreate all managed indexes)
echo "Clearing Elasticsearch indexes..."
PYTHONPATH=src ELASTICSEARCH_URL="${ELASTICSEARCH_URL:-http://localhost:9200}" \
  python3 scripts/clear_es_data.py
echo "Elasticsearch cleared."
