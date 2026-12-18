FROM debian:bookworm-slim@sha256:311f7a192fd9a92b165a86b32fa3aae9005b11849bfb1db2d4fd784559ee464f AS base

FROM base AS release
ADD --checksum=sha256:a5afc157199b214862230d39b6e9bb66e5401e66e7bf021ed34fa817eed5f67d https://github.com/ggml-org/llama.cpp/releases/download/b13409/llama-b13409-bin-ubuntu-x64.tar.gz /tmp/llama.tar.gz
RUN mkdir /opt/llama && tar -xzf /tmp/llama.tar.gz --strip-components=1 -C /opt/llama \
    --wildcards '*/llama-server' '*/lib*.so*'

FROM base
RUN apt-get update && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends libgomp1 libssl3 libstdc++6 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=release /opt/llama /opt/llama
ENV LD_LIBRARY_PATH=/opt/llama HOME=/tmp
WORKDIR /opt/llama
USER 8737:8737
RUN /opt/llama/llama-server --version
ENTRYPOINT ["/opt/llama/llama-server"]
