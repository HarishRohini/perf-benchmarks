# The default image builds, tests and benchmarks everything.
FROM eclipse-temurin:25-jdk AS work
RUN apt-get update && apt-get install -y --no-install-recommends g++ python3 strace && rm -rf /var/lib/apt/lists/*
WORKDIR /kv-store
COPY . .
RUN scripts/build.sh
CMD ["sh", "-c", "python3 tests/run.py && python3 tests/server.py && python3 tests/client.py"]

# The smallest image that runs each server, to compare what has to be shipped.
FROM work AS packed
RUN mkdir -p /ship/cpp /ship/java/classes/kv && \
    g++ -std=c++20 -O2 -static -s cpp/server.cpp -o /ship/cpp/server && \
    jlink --add-modules java.base --strip-java-debug-attributes --no-header-files --no-man-pages --compress zip-6 \
        --output /ship/java/runtime && \
    cd build/java/kv && cp Server*.class Protocol*.class Store.class 'Store$Sink.class' StandardStore.class TunedStore.class \
        /ship/java/classes/kv/

FROM scratch AS ship-cpp
COPY --from=packed /ship/cpp/server /server
ENTRYPOINT ["/server"]

FROM debian:trixie-slim AS ship-java
COPY --from=packed /ship/java /app
ENTRYPOINT ["/app/runtime/bin/java", "-cp", "/app/classes", "kv.Server"]

FROM work
