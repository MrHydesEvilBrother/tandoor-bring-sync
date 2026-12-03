# Build only from an explicitly selected, tested multiarch digest.
ARG BASE_IMAGE
FROM ${BASE_IMAGE}
COPY notices/ /usr/share/doc/tandoor-bring-sync-container/notices/
COPY CONTAINER_DISTRIBUTION.md CONTAINER_DISTRIBUTION.de.md /usr/share/doc/tandoor-bring-sync-container/
