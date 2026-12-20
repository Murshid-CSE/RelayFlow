ARG RELAYFLOW_TOOLCHAIN=toolchain
FROM ubuntu:24.04 AS toolchain
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    build-essential cmake ninja-build libssl-dev openssl libsqlite3-dev sqlite3 libgtest-dev \
    python3 gdb ca-certificates && rm -rf /var/lib/apt/lists/*
WORKDIR /work

FROM ${RELAYFLOW_TOOLCHAIN} AS build
WORKDIR /work
COPY . .
RUN cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=RelWithDebInfo && cmake --build build -j 4
FROM build AS test
RUN ctest --test-dir build --output-on-failure

FROM build AS demo
USER 1000:1000
CMD ["bash","scripts/demo.sh","build"]
