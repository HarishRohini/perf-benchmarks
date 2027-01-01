FROM eclipse-temurin:25-jdk
RUN apt-get update && apt-get install -y --no-install-recommends g++ python3 && rm -rf /var/lib/apt/lists/*
WORKDIR /kv-store
COPY . .
RUN scripts/build.sh
CMD ["sh", "-c", "python3 tests/run.py && python3 tests/server.py"]
