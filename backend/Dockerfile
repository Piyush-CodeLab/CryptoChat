# syntax=docker/dockerfile:1
# CryptoChat backend with real ML-KEM (liboqs). Build context: backend/

# ---------- Stage 1: build a minimal liboqs (ML-KEM-768 only) ----------
FROM python:3.12-slim AS liboqs-build
ARG LIBOQS_VERSION=0.16.0
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential cmake ninja-build git ca-certificates \
    && rm -rf /var/lib/apt/lists/*
RUN git clone --depth 1 --branch ${LIBOQS_VERSION} https://github.com/open-quantum-safe/liboqs.git /src/liboqs
WORKDIR /src/liboqs
RUN cmake -S . -B build -GNinja \
    -DBUILD_SHARED_LIBS=ON \
    -DOQS_BUILD_ONLY_LIB=ON \
    -DOQS_USE_OPENSSL=OFF \
    -DOQS_MINIMAL_BUILD="KEM_ml_kem_768" \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_INSTALL_PREFIX=/opt/liboqs \
    && cmake --build build -j"$(nproc)" \
    && cmake --install build

# ---------- Stage 2: runtime ----------
FROM python:3.12-slim
COPY --from=liboqs-build /opt/liboqs /opt/liboqs
# liboqs-python looks in $OQS_INSTALL_PATH/lib. Without it, the slim image (no gcc/ld) cannot
# find the library and the wrapper tries to `git clone` + build liboqs at import time.
ENV OQS_INSTALL_PATH=/opt/liboqs \
    LD_LIBRARY_PATH=/opt/liboqs/lib \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app
COPY requirements.txt .
# liboqs-python must match the liboqs C library version (0.16.x)
RUN pip install --no-cache-dir -r requirements.txt "liboqs-python==0.16.0.2"

# Fail the BUILD (instead of silently shipping the SHA3 simulation) if ML-KEM is unavailable.
RUN python -c "import oqs; assert 'ML-KEM-768' in oqs.get_enabled_kem_mechanisms(), 'ML-KEM-768 missing'; print('liboqs OK')"

COPY server.py .
RUN useradd --create-home --uid 10001 app
USER app

# Refuse simulated handshakes in production; Render injects PORT.
ENV REQUIRE_REAL_KEM=1
EXPOSE 8765
CMD ["python", "server.py"]