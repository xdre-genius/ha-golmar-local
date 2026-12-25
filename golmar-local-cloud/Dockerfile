ARG BUILD_FROM
FROM ${BUILD_FROM}

# Emulator core is stdlib-only; python3 + openssl (self-signed cert) + iproute2
# (host IP) + dnsmasq (optional built-in DNS). ffmpeg + py3-cryptography add the
# optional live-video path (/stream.ts); the rest works without them.
RUN apk add --no-cache python3 openssl iproute2 dnsmasq ffmpeg py3-cryptography

COPY emulator/qvemu.py /opt/qvemu.py
COPY emulator/qvvideo.py /opt/qvvideo.py
COPY emulator/qvdoor.py /opt/qvdoor.py
COPY emulator/stream_hub.py /opt/stream_hub.py
COPY emulator/mpegts_video.py /opt/mpegts_video.py
COPY emulator/control_auth.py /opt/control_auth.py
COPY golmar_config.py /opt/golmar_config.py
COPY run.sh /run.sh
RUN chmod a+x /run.sh

CMD [ "/run.sh" ]
