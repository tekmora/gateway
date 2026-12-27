# LiteLLM v1.115.1 with credential-safe Prisma argv, centralized object-permission
# cache invalidation, and source-bound logical candidate token-limit filtering.
ARG LITELLM_DERIVATIVE_VERSION=1.115.1-cordana2
FROM ghcr.io/berriai/litellm:v1.115.1@sha256:77a5829661ef3bcf03ba661ce9e59668ceaab6e1d1dc6dc52b14811209c43110

ARG SOURCE_REVISION=unknown
ARG LITELLM_DERIVATIVE_VERSION

LABEL org.opencontainers.image.source="https://github.com/tekmora/gateway" \
      org.opencontainers.image.revision="${SOURCE_REVISION}" \
      org.opencontainers.image.version="${LITELLM_DERIVATIVE_VERSION}" \
      org.opencontainers.image.description="LiteLLM v1.115.1 with credential-safe Prisma arguments, centralized permission-cache invalidation, and opt-in candidate token-limit filtering"

COPY --chown=65532:65532 patch_support.py \
     patch_prisma_argv.py verify_prisma_argv_runtime.py \
     patch_object_permission_cache.py verify_object_permission_cache_runtime.py \
     patch_adaptive_candidate_limits.py verify_adaptive_candidate_limits_runtime.py \
     /tmp/litellm-image/
COPY --chown=65532:65532 patches/v1.115.1/ \
     /tmp/litellm-image/patches/v1.115.1/

RUN export LITELLM_LOCAL_MODEL_COST_MAP=True \
    && /app/.venv/bin/python /tmp/litellm-image/patch_prisma_argv.py apply \
    && /app/.venv/bin/python /tmp/litellm-image/patch_prisma_argv.py verify \
    && /app/.venv/bin/python /tmp/litellm-image/patch_object_permission_cache.py apply \
    && /app/.venv/bin/python /tmp/litellm-image/patch_object_permission_cache.py verify \
    && /app/.venv/bin/python /tmp/litellm-image/patch_adaptive_candidate_limits.py apply \
    && /app/.venv/bin/python /tmp/litellm-image/patch_adaptive_candidate_limits.py verify \
    && PYTHONPYCACHEPREFIX=/tmp/litellm-image/pycache \
      /app/.venv/bin/python -m compileall -q \
      /app/.venv/lib/python3.13/site-packages/litellm/proxy/db/check_migration.py \
      /app/.venv/lib/python3.13/site-packages/litellm_proxy_extras/utils.py \
      /app/.venv/lib/python3.13/site-packages/litellm/proxy/management_helpers/object_permission_utils.py \
      /app/.venv/lib/python3.13/site-packages/litellm/router_strategy/complexity_router/config.py \
      /app/.venv/lib/python3.13/site-packages/litellm/router_strategy/complexity_router/complexity_router.py \
      /app/.venv/lib/python3.13/site-packages/litellm/router_rust/steps/precall.py \
    && /app/.venv/bin/python /tmp/litellm-image/verify_prisma_argv_runtime.py \
    && /app/.venv/bin/python /tmp/litellm-image/verify_object_permission_cache_runtime.py \
    && /app/.venv/bin/python /tmp/litellm-image/verify_adaptive_candidate_limits_runtime.py \
    && rm -rf /tmp/litellm-image
