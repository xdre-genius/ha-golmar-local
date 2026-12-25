# Standalone image (no Home Assistant add-on / Supervisor needed).
# Build context must be the REPOSITORY ROOT so the emulator is in reach:
#   docker compose -f standalone/docker-compose.yml up -d --build
FROM python:3.12-alpine

# openssl/dnsmasq/iproute2 for the core; ffmpeg + cryptography for live video.
# cryptography via pip (musllinux wheel) so it matches this image's python3.12.
RUN apk add --no-cache openssl dnsmasq iproute2 ffmpeg \
    && pip install --no-cache-dir cryptography

COPY golmar-local-cloud/emulator/qvemu.py /opt/qvemu.py
COPY golmar-local-cloud/emulator/qvvideo.py /opt/qvvideo.py
COPY golmar-local-cloud/emulator/qvdoor.py /opt/qvdoor.py
COPY golmar-local-cloud/emulator/stream_hub.py /opt/stream_hub.py
COPY golmar-local-cloud/emulator/mpegts_video.py /opt/mpegts_video.py
COPY golmar-local-cloud/emulator/control_auth.py /opt/control_auth.py
COPY golmar-local-cloud/golmar_config.py /opt/golmar_config.py
COPY standalone/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

ENTRYPOINT ["/entrypoint.sh"]
