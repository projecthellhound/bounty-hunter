# Bounty Hunter ("Beast") — containerized so ANY host OS (Linux, macOS, Windows)
# can run the full Linux recon/exploit toolchain without a native install.
#
#   docker build -t beast .
#   docker run --rm -it -p 8787:8787 -p 3220:3220 -v beast-data:/root/.beast beast
#   # then open http://localhost:8787 in your browser

FROM debian:bookworm-slim

ENV DEBIAN_FRONTEND=noninteractive \
    HOME=/root \
    PATH="/root/.beast-env/bin:/root/go/bin:/root/.pdtm/go/bin:/usr/local/go/bin:${PATH}"

# Node 22 pinned (Debian ships 18; "LTS" now resolves to 26 without corepack).
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates git curl build-essential \
      python3 python3-venv python3-pip python3-dev \
      golang-go nmap \
    && rm -rf /var/lib/apt/lists/* \
    && curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/* \
    && node -v

WORKDIR /opt/bounty-hunter
COPY . .

RUN find . -type f \( -name "*.sh" -o -name "*.desktop" \) -exec sed -i 's/\r$//' {} + \
    && chmod +x install.sh && SKIP_OLLAMA=1 ./install.sh

RUN test -f beast_gui/brain/.next/BUILD_ID

ENV BEAST_GUI_HOST=0.0.0.0 \
    BEAST_GUI_PORT=8787
EXPOSE 8787 3220

VOLUME ["/root/.beast"]

ENTRYPOINT ["/root/.beast-env/bin/python", "-m", "beast_gui.backend.server"]