#!/bin/bash
# Start the MongoDB that the integration tests need: one node of the version
# docker-compose.yaml uses, as replica set rs0 on port 27017.
set -euo pipefail

NAME=kugelpos-ci-mongodb
WAIT_SECONDS=60
COMPOSE_FILE="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)/services/docker-compose.yaml"

IMAGE=$(sed -nE 's/^ +image: (mongo:[^ ]+) *$/\1/p' "$COMPOSE_FILE")
if [ "$(wc -w <<< "$IMAGE")" -ne 1 ]; then
    echo "::error::expected one mongo image in $COMPOSE_FILE, found: ${IMAGE:-none}"
    exit 1
fi

# The open-file limit is the one docker-compose.yaml sets, for the same reason
docker run --detach --name "$NAME" --publish 27017:27017 --ulimit nofile=65536:65536 \
    "$IMAGE" --replSet rs0 --bind_ip_all

# Starts the replica set once, then says whether this node accepts writes
READY='
try { rs.status() } catch (e) { rs.initiate({_id: "rs0", members: [{_id: 0, host: "localhost:27017"}]}) }
quit(db.hello().isWritablePrimary ? 0 : 1)'

SECONDS=0  # Count from here, not the time it took to pull the image
while [ "$SECONDS" -lt "$WAIT_SECONDS" ]; do
    if timeout 10 docker exec "$NAME" mongosh --quiet --eval "$READY" > /dev/null 2>&1; then
        echo "$IMAGE accepts writes after ${SECONDS}s"
        exit 0
    fi
    sleep 1
done

echo "::error::$IMAGE did not accept writes within ${WAIT_SECONDS}s"
docker logs --tail 100 "$NAME"
exit 1
