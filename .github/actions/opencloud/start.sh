#!/usr/bin/env bash
# Start a throwaway OpenCloud server for integration tests. Plain HTTP and basic auth keep the
# test setup simple; the processor itself authenticates with an app token as in production.
# The built-in identity provider refuses plain HTTP and is unused, as in production.
set -euo pipefail

docker run --detach --name opencloud-test --publish 9200:9200 \
  --env OC_URL=http://localhost:9200 \
  --env OC_INSECURE=true \
  --env PROXY_TLS=false \
  --env PROXY_ENABLE_BASIC_AUTH=true \
  --env OC_EXCLUDE_RUN_SERVICES=idp \
  --env IDM_ADMIN_PASSWORD=admin \
  --env OC_LOG_LEVEL=warn \
  --entrypoint sh "$IMAGE" \
  -c 'opencloud init --insecure true --admin-password admin >/dev/null; opencloud server'

for _ in $(seq 60); do
  if curl --silent --fail --user admin:admin http://localhost:9200/graph/v1.0/me >/dev/null; then
    exit 0
  fi
  sleep 2
done
docker logs opencloud-test | tail -50
exit 1
