#!/usr/bin/env python3
"""Golmar/Quvii local-cloud emulator.

Reimplements, for interoperability with your OWN device on your OWN network,
the small part of the Golmar/Quvii cloud that the ART4HW / G2Call+ monitor needs
in order to stay functional offline:

  * TLS "discovery" endpoint (HTTPS 443, path /mst/query)
  * MQTT broker (the monitor's control channel)
  * a "fake S3" receiver for the doorbell snapshot the monitor uploads on a call
  * an HTTP control API for Home Assistant (ring state, snapshot, wake, status)

It ships with NO device data. Everything device-specific (the device id, the
discovery blob and the IoT "shadow") is learned from YOUR device at home in
BOOTSTRAP mode and stored under the data dir, which is git-ignored.

This project is not affiliated with, endorsed by, or connected to Golmar or
Quvii. Use it only with hardware you own. See docs/LEGAL.md.

Modes (option `mode`):
  bootstrap : transparent MQTT/discovery proxy to the REAL cloud (resolved via
              an upstream DNS so the local DNS hijack does not loop), capturing
              the discovery blob and the IoT shadow as it flows. Make one test
              call so the snapshot/alarm path is exercised, then switch to
              `offline`.
  offline   : fully local. No contact with the real cloud. Serves the captured
              discovery from cache and emulates the MQTT/IoT provisioning so the
              monitor reports doorbell calls and uploads the snapshot locally.
"""
import copy
import datetime
import ipaddress
import json
import os
import queue
import random
import re
import select
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time

# --------------------------------------------------------------------------- #
# Configuration (Supervisor options, user config, then environment overrides)
# --------------------------------------------------------------------------- #
DATA = os.environ.get("DATA_DIR", "/data")


from control_auth import authorized, request_path
from golmar_config import load_options, option
from mpegts_video import H264TsMuxer
from qvdoor import unlock_envelope
from stream_hub import HubSink, StreamHub, VideoDemand

_OPTS = load_options()


def opt(key, default=None, cast=None):
    val = option(_OPTS, key, default)
    if cast and val is not None:
        try:
            val = cast(val)
        except Exception:
            val = default
    return val


MODE = str(opt("mode", "offline")).lower()           # bootstrap | offline
AUTO_OFFLINE = bool(opt("auto_offline", True))        # flip to offline once captured
DNS_SERVER = bool(opt("dns_server", False))           # handled by run.sh; reported in /status
DISCOVERY_HOST = opt("discovery_host", "golmar.qvcloud.net")
BROKER_HOST = opt("broker_host", "mqttsr1.qvcloud.net")
UPSTREAM_DNS = opt("upstream_dns", "1.1.1.1")         # to reach the real cloud in bootstrap
# Protection of the HTTP control API (port 8099). control_token: shared secret
# required on every request (empty = no check, as before). control_bind: address to
# listen on; "127.0.0.1" hides the API from the LAN when Home Assistant runs on the
# same host (host networking).
CONTROL_TOKEN = str(opt("control_token", "") or "")
CONTROL_BIND = str(opt("control_bind", "0.0.0.0") or "0.0.0.0").strip()
OEM = opt("oem", "") or ""                            # optional, only used for p2p video wake
SERVER_IP_FORCED = opt("server_ip", "") or ""
FORCE_QUERY_DELAY_MS = int(opt("force_query_delay_ms", 15000) or 15000)
RING_SECONDS = int(opt("ring_seconds", 30) or 30)
# URL del webhook de HA para avisar del timbre al instante (push, no polling).
HA_RING_WEBHOOK = opt("ha_ring_webhook", "") or ""
WAKE_SECONDS = int(opt("wake_seconds", 90) or 90)
PUBACK = bool(opt("puback", True))
VERBOSE = bool(opt("verbose", False))

# Door open (local /tdkcgi unlock, sent straight to the monitor; disabled unless a
# device password is set). monitor_ip is auto-detected from the device if left empty.
DEVICE_PASSWORD = opt("device_password", "") or ""
DOOR_UNLOCK_PASSWORD = opt("door_unlock_password", "") or ""
MONITOR_IP = opt("monitor_ip", "") or ""
DOOR_CHANNEL = int(opt("door_channel", 1) or 1)
LOCK_NUMBER = int(opt("lock_number", 1) or 1)
DOOR_PW_SHA256 = bool(opt("door_password_sha256", True))

# Live video (local 34567 stream, clean-room reimplementation in qvvideo.py).
# A cloud-issued auth code can override the label code for device authentication. The
# monitor IP is auto-detected like the door. Served on demand at /stream.ts.
VIDEO_AUTH_CODE = (opt("video_auth_code", "") or "").strip()
VIDEO_AUTH_VALID = not VIDEO_AUTH_CODE or bool(re.fullmatch(r"[0-9a-fA-F]{64}", VIDEO_AUTH_CODE))
VIDEO_CREDENTIAL = VIDEO_AUTH_CODE or DEVICE_PASSWORD
VIDEO_STREAM_KEY = opt("video_stream_key", "") or ""
VIDEO_STREAM_KEY_VALID = not VIDEO_STREAM_KEY or (
    len(VIDEO_STREAM_KEY.encode("utf-8")) == 32 and "\0" not in VIDEO_STREAM_KEY
)
VIDEO_CHANNEL = int(opt("video_channel", 1) or 1)
VIDEO_STREAM = int(opt("video_stream", 2) or 2)       # 2 = "low" substream (CIF)
STREAM_PORT = int(opt("stream_port", 34567) or 34567)
VIDEO_AUDIO = bool(opt("video_audio", False))         # optional G.711 audio mux
VIDEO_ALWAYS_ON = bool(opt("video_always_on", False)) # keep a shared upstream alive

CERT = os.environ.get("TLS_CERT", os.path.join(DATA, "cert.pem"))
KEY = os.environ.get("TLS_KEY", os.path.join(DATA, "key.pem"))
LOGDIR = DATA
LOG = os.path.join(DATA, "capture.log")
LOG_MAX_BYTES = 5 * 1024 * 1024

UPLOADS = os.path.join(DATA, "uploads")
LAST_JPG = os.path.join(UPLOADS, "last.jpg")
DISC_FILE = os.path.join(DATA, "discovery_cache.bin")
SHADOW_FILE = os.path.join(DATA, "iot_responses.json")
DEVICE_FILE = os.path.join(DATA, "device.json")
WAKE_FILE = os.path.join(DATA, "wake_now")
CAPTURED_FILE = os.path.join(DATA, ".captured")  # marker: bootstrap finished, stay offline

# Effective mode at runtime. Starts as configured; bootstrap flips it to offline
# (if auto_offline) once the discovery blob + shadow + device id are captured, so
# the device is never contacted again - including across restarts (marker file).
_runtime_mode = MODE

SERVER_PORT = 32100  # our (unanswered) P2P port; forcing a failed p2p frees the LAN media slot

BENIGN_CMDS = {"register", "unregister", "heartbeat", "keepalive", "ping",
               "pong", "p2pconnect", "online", "offline", "waken",
               "query-hlrv2", "shadow", "thing", "report", "status"}
RING_HINTS = ("call", "bell", "ring", "alarm", "visitor", "incall", "callin",
              "doorbell", "press", "knock")
# doorbell/alarm event codes seen in dev-report-alarm-v2 (19 = doorbell ring, 20 = end)
ALARM_EVENT_RE = re.compile(
    r'"(alarm[-_a-z]*event|event|alarmtype|type)"\s*:\s*"?(19|7|20|38|47|63)\b')

_lock = threading.Lock()
_ring_until = 0.0
_wake_until = 0.0
_video_flowing = threading.Event()
_last_audio_at = 0.0
_stream_hub = StreamHub()
_video_demand = VideoDemand(_stream_hub)
_video_requested = threading.Event()
_last_reconnect = 0.0
_device_ip = ""            # last IP the monitor connected from (for local door open)
_disc_lock = threading.Lock()
_disc_cache = {"body": None, "ts": 0.0}


def _note_device_ip(ip):
    """Remember the IP the monitor connects from, so we can reach its local CGI."""
    global _device_ip
    if ip and ip != _device_ip:
        _device_ip = ip


def _wait_tcp(host, port, timeout, should_stop=lambda: False):
    end = time.time() + timeout
    while time.time() < end and not should_stop():
        try:
            with socket.create_connection((host, int(port)), timeout=1.5):
                return True
        except OSError:
            time.sleep(0.5)
    return False


# --------------------------------------------------------------------------- #
# Logging / state
# --------------------------------------------------------------------------- #
def log(*a):
    line = datetime.datetime.now().strftime("%H:%M:%S.%f ")[:-3] + " ".join(str(x) for x in a)
    with _lock:
        try:
            if os.path.exists(LOG) and os.path.getsize(LOG) > LOG_MAX_BYTES:
                os.replace(LOG, LOG + ".1")
        except OSError:
            pass
        try:
            with open(LOG, "a") as f:
                f.write(line + "\n")
                f.flush()
        except Exception:
            pass
    print(line, flush=True)


def vlog(*a):
    if VERBOSE:
        log(*a)


def dump(b, n=512):
    # MQTT payloads can contain device credentials and cloud access keys.
    return f"[{len(b)}B]"


def ring_active():
    return time.time() < _ring_until


def wake_active():
    return time.time() < _wake_until or VIDEO_ALWAYS_ON or _video_demand.wanted()


def video_wanted():
    return VIDEO_ALWAYS_ON or _video_demand.wanted()


def request_video_preview():
    """Wake the monitor and keep a preview ready for a bounded period."""
    _video_demand.request_preview(WAKE_SECONDS)
    _video_requested.set()


def should_inject_p2p(last_p2p):
    # A second P2P request can replace the monitor's active media session.
    # Retry only while no video has arrived.
    retry_seconds = 15 if VIDEO_ALWAYS_ON else 55
    return (wake_active() and not _video_flowing.is_set() and
            time.time() - last_p2p > retry_seconds)


def _notify_ha_ring():
    """POST a fuego-y-olvido al webhook de HA para que reaccione al timbre al
    instante (push) en vez de sondear /status. Nunca bloquea al llamante."""
    if not HA_RING_WEBHOOK:
        return

    def _do():
        try:
            import urllib.request
            req = urllib.request.Request(HA_RING_WEBHOOK, data=b"{}",
                headers={"Content-Type": "application/json"}, method="POST")
            urllib.request.urlopen(req, timeout=3).read()
        except Exception as e:
            log(f"HA ring webhook failed: {type(e).__name__}")
    threading.Thread(target=_do, daemon=True).start()

def flag_ring(source, detail=""):
    global _ring_until
    was_active = time.time() < _ring_until
    _ring_until = time.time() + RING_SECONDS
    log(f"*** DOORBELL CALL detected ({source}): window {RING_SECONDS}s *** {detail}")
    if not was_active:
        _notify_ha_ring()


def mark_reconnect():
    global _last_reconnect
    _last_reconnect = time.time()


def looks_like_ring(text):
    t = (text or "").lower()
    return any(h in t for h in RING_HINTS)


# --------------------------------------------------------------------------- #
# Learned device identity (devid), persisted
# --------------------------------------------------------------------------- #
_device = {"devid": "", "oem": OEM}
try:
    with open(DEVICE_FILE) as _f:
        _d = json.load(_f)
        if isinstance(_d, dict):
            _device.update({k: _d[k] for k in ("devid", "oem") if _d.get(k)})
except Exception:
    pass

_DEVID_RE = re.compile(r"(?:tdk/iot/(?:thing|shadow|alarm)[\w/]*?/|device/ust/json/|^)"
                       r"([0-9a-z]{10,20})(?:/ust/json)?$")


def devid():
    return _device.get("devid") or ""


def _save_device():
    try:
        with open(DEVICE_FILE, "w") as f:
            json.dump(_device, f)
    except Exception as e:
        log(f"device save failed: {e!r}")


def learn_devid(topic):
    """Learn the device id from an MQTT topic the monitor subscribes/publishes.
    Topics look like '<devid>/ust/json', 'tdk/iot/thing/get/<devid>',
    'tdk/iot/alarm/dev/report/<devid>', 'device/ust/json/<devid>'."""
    if _device["devid"] or not topic:
        return
    cand = None
    m = re.search(r"tdk/iot/(?:thing|shadow)/(?:get|update)/([0-9a-z]{10,20})$", topic)
    if m:
        cand = m.group(1)
    if not cand:
        m = re.search(r"tdk/iot/alarm/dev/report/([0-9a-z]{10,20})$", topic)
        if m:
            cand = m.group(1)
    if not cand:
        m = re.match(r"([0-9a-z]{10,20})/ust/json$", topic)
        if m:
            cand = m.group(1)
    if not cand:
        m = re.search(r"device/ust/json/([0-9a-z]{10,20})$", topic)
        if m:
            cand = m.group(1)
    if cand:
        _device["devid"] = cand
        _save_device()
        log(f"learned device id from topic {topic!r}")
        _maybe_complete_bootstrap()


# --------------------------------------------------------------------------- #
# Minimal DNS resolver (bootstrap only): reach the REAL cloud despite the local
# DNS rewrite that points its hostnames at us. Queries an upstream resolver
# directly over UDP for an A record.
# --------------------------------------------------------------------------- #
def resolve_a(host, resolver=None, timeout=5):
    resolver = resolver or UPSTREAM_DNS
    tid = random.randrange(0x10000)
    q = struct.pack(">HHHHHH", tid, 0x0100, 1, 0, 0, 0)
    for part in host.split("."):
        q += bytes([len(part)]) + part.encode()
    q += b"\x00" + struct.pack(">HH", 1, 1)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        s.sendto(q, (resolver, 53))
        data, _ = s.recvfrom(2048)
    finally:
        s.close()
    ancount = struct.unpack(">H", data[6:8])[0]
    i = 12
    while data[i] != 0:
        i += data[i] + 1
    i += 5  # null + qtype + qclass
    ips = []
    for _ in range(ancount):
        if data[i] & 0xC0:
            i += 2
        else:
            while data[i] != 0:
                i += data[i] + 1
            i += 1
        rtype, _cls, _ttl, rdlen = struct.unpack(">HHIH", data[i:i + 10])
        i += 10
        if rtype == 1 and rdlen == 4:
            ips.append(".".join(str(b) for b in data[i:i + 4]))
        i += rdlen
    if not ips:
        raise RuntimeError(f"no A record for {host}")
    return ips


# --------------------------------------------------------------------------- #
# TLS contexts
# --------------------------------------------------------------------------- #
def server_ctx(*, tls12_only=False, on_sni=None):
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    if tls12_only:
        # The vendor discovery endpoint negotiates TLS 1.2. Some embedded
        # HTTPS clients fail when offered a TLS 1.3 server.
        c.maximum_version = ssl.TLSVersion.TLSv1_2
    c.load_cert_chain(CERT, KEY)
    c.verify_mode = ssl.CERT_NONE
    if on_sni is not None:
        c.set_servername_callback(on_sni)
    try:
        c.set_ciphers("DEFAULT:@SECLEVEL=0")  # the monitor uses old TLS/ciphers
    except Exception:
        pass
    return c


def client_ctx():
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    c.check_hostname = False
    c.verify_mode = ssl.CERT_NONE
    try:
        c.set_ciphers("DEFAULT:@SECLEVEL=0")
    except Exception:
        pass
    return c


def _detect_own_ip():
    if SERVER_IP_FORCED:
        return SERVER_IP_FORCED
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect((UPSTREAM_DNS, 53))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


SERVER_IP = _detect_own_ip()


# --------------------------------------------------------------------------- #
# MQTT helpers
# --------------------------------------------------------------------------- #
def enc_rl(n):
    out = bytearray()
    while True:
        b = n % 128
        n //= 128
        if n > 0:
            b |= 0x80
        out.append(b)
        if n == 0:
            break
    return bytes(out)


def mk_publish(topic, payload):
    tb = topic.encode("utf-8")
    pb = payload if isinstance(payload, bytes) else payload.encode("utf-8")
    var = bytes([len(tb) >> 8, len(tb) & 0xFF]) + tb + pb
    return bytes([0x30]) + enc_rl(len(var)) + var


def parse_publish(pkt):
    try:
        i = 1
        mult = 1
        rl = 0
        while True:
            b = pkt[i]
            i += 1
            rl += (b & 0x7F) * mult
            if not (b & 0x80):
                break
            mult *= 128
        body = pkt[i:i + rl]
        qos = (pkt[0] >> 1) & 0x03
        j = 0
        tlen = (body[j] << 8) | body[j + 1]
        j += 2
        topic = body[j:j + tlen].decode("utf-8", "replace")
        j += tlen
        if qos > 0:
            j += 2
        return topic, body[j:]
    except Exception as e:
        return None, b"parse_error:" + repr(e).encode()


def parse_subscribe_topics(pkt):
    """Return the list of topics in a SUBSCRIBE packet."""
    try:
        i = 1
        mult = 1
        rl = 0
        while True:
            b = pkt[i]
            i += 1
            rl += (b & 0x7F) * mult
            if not (b & 0x80):
                break
            mult *= 128
        body = pkt[i:i + rl]
        j = 2  # skip packet id
        topics = []
        while j < len(body):
            tlen = (body[j] << 8) | body[j + 1]
            j += 2
            topics.append(body[j:j + tlen].decode("utf-8", "replace"))
            j += tlen + 1  # + requested qos
        return topics
    except Exception:
        return []


def parse_mqtt_connect(pkt):
    """pkt starting right after the remaining-length field."""
    try:
        i = 0
        plen = (pkt[i] << 8) | pkt[i + 1]
        i += 2
        proto = pkt[i:i + plen].decode("latin1")
        i += plen
        level = pkt[i]
        i += 1
        flags = pkt[i]
        i += 1
        ka = (pkt[i] << 8) | pkt[i + 1]
        i += 2
        out = {"proto": proto, "level": level, "flags": hex(flags), "keepalive": ka}

        def rstr():
            nonlocal i
            n = (pkt[i] << 8) | pkt[i + 1]
            i += 2
            s = pkt[i:i + n]
            i += n
            return s

        out["client_id"] = rstr().decode("latin1", "replace")
        if flags & 0x04:
            rstr()
            rstr()
        if flags & 0x80:
            rstr()
        if flags & 0x40:
            rstr()
        return out
    except Exception as e:
        return {"parse_error": repr(e)}


def _skip_rl(pkt):
    i = 1
    while pkt[i] & 0x80:
        i += 1
    return i + 1


def _recv_exact(sock, n):
    buf = b""
    while len(buf) < n:
        try:
            d = sock.recv(n - len(buf))
        except socket.timeout:
            continue
        except Exception:
            return None
        if not d:
            return None
        buf += d
    return buf


def _read_mqtt_packet(sock):
    b0 = _recv_exact(sock, 1)
    if not b0:
        return None
    rlb = bytearray()
    mult = 1
    rl = 0
    while True:
        x = _recv_exact(sock, 1)
        if not x:
            return None
        rlb.append(x[0])
        rl += (x[0] & 0x7F) * mult
        if not (x[0] & 0x80):
            break
        mult *= 128
        if len(rlb) > 4:
            return None
    payload = _recv_exact(sock, rl) if rl else b""
    if rl and payload is None:
        return None
    return b0 + bytes(rlb) + payload


# --------------------------------------------------------------------------- #
# IoT emulation payloads
# --------------------------------------------------------------------------- #
def build_register_reply(userdata):
    return json.dumps({
        "content": {"expire": "0",
                    "heartbeat": {"interval": 300000, "reconnect": 280000},
                    "result": {"code": "0"},
                    "waken": {"alive": 60000, "retryinterval": 3000, "retrytimes": 5}},
        "header": {"command": "register", "user-data": userdata, "version": "v3.2.4.9"},
    }, separators=(",", ":"))


def _load_shadow_reply():
    try:
        with open(SHADOW_FILE) as fh:
            v = json.load(fh)
        return v.get("shadow_reply") if isinstance(v, dict) else None
    except Exception:
        return None


def _rewrite_node(o):
    """In place: point serverHost at us and renew the upload key expiry."""
    if isinstance(o, dict):
        for k, v in list(o.items()):
            if k == "serverHost" and isinstance(v, str):
                o[k] = f"https://{DISCOVERY_HOST}"
            elif k in ("csKeyExpire", "expire") and isinstance(v, (int, float, str)):
                try:
                    o[k] = int(time.time() * 1000) + 30 * 86400 * 1000
                except Exception:
                    pass
            else:
                _rewrite_node(v)
    elif isinstance(o, list):
        for v in o:
            _rewrite_node(v)


def _find_keyed(o, key):
    """All sub-objects stored under `key` anywhere in the shadow."""
    out = []
    if isinstance(o, dict):
        for k, v in o.items():
            if k == key and isinstance(v, (dict, list)):
                out.append(v)
            else:
                out.extend(_find_keyed(v, key))
    elif isinstance(o, list):
        for v in o:
            out.extend(_find_keyed(v, key))
    return out


def _server_host_of(o):
    """First serverHost value found in a sub-object, or None."""
    if isinstance(o, dict):
        for k, v in o.items():
            if k == "serverHost" and isinstance(v, str):
                return v
            r = _server_host_of(v)
            if r is not None:
                return r
    elif isinstance(o, list):
        for v in o:
            r = _server_host_of(v)
            if r is not None:
                return r
    return None


def _blank_server_host(o):
    """Set every serverHost to '' in place (restores a desired/reported delta)."""
    if isinstance(o, dict):
        for k, v in o.items():
            if k == "serverHost" and isinstance(v, str):
                o[k] = ""
            else:
                _blank_server_host(v)
    elif isinstance(o, list):
        for v in o:
            _blank_server_host(v)


def _rewrite_shadow(payload):
    """Point the snapshot upload (serverHost) at us and renew the key expiry so
    the monitor uploads the doorbell photo to our fake-S3 instead of AWS.

    We rewrite ONLY the shadow's `desired` state, never `reported`. The monitor
    adopts a new serverHost only when it sees desired != reported (a config
    delta); if both carry our host there is no delta and it keeps uploading to
    its cached AWS host, so the photo never reaches our fake-S3. Leaving
    `reported` as the captured AWS host preserves that delta."""
    try:
        obj = json.loads(payload.decode("utf-8", "replace")) if isinstance(payload, bytes) else payload
        desired = _find_keyed(obj, "desired")
        if desired:
            for d in desired:
                _rewrite_node(d)
        else:
            # flat/older shadow shape with no desired/reported split
            _rewrite_node(obj)
        return obj
    except Exception as e:
        log(f"shadow rewrite failed: {e!r}")
        return None


def _shadow_delta_guard(shrep):
    """Restore the desired/reported serverHost delta before serving. A shadow
    captured by an older build may have had `reported` rewritten to our host
    too; then reported.serverHost == desired.serverHost, the monitor sees no
    delta and never adopts our host. Blank reported.serverHost in that case so
    the delta returns. Operates on the (copied) object the caller passes in."""
    try:
        desired = _find_keyed(shrep, "desired")
        d_host = _server_host_of(desired[0]) if desired else None
        if d_host:
            for rep in _find_keyed(shrep, "reported"):
                if _server_host_of(rep) == d_host:
                    _blank_server_host(rep)
    except Exception:
        pass
    return shrep


# --------------------------------------------------------------------------- #
# P2P wake (video): reimplementation of CreateSessionFlag for a p2pconnect push
# --------------------------------------------------------------------------- #
def create_session_flag(server_ip, server_port, counter, device_id, rng):
    ip_value = int(ipaddress.IPv4Address(server_ip))
    base = f"{ip_value:08x}{server_port:05d}{counter:05d}"
    prefix_len = 64 - len(base)
    injected = device_id[4:]
    chars = ["\x00"] * 64
    chars[prefix_len:] = list(base)
    positions = rng.sample(range(prefix_len), min(len(injected), prefix_len))
    pmap = dict(zip(positions, injected))
    for i in range(prefix_len):
        chars[i] = pmap.get(i, chr(ord("a") + rng.randrange(26)))
    return "".join(chars)


def build_p2pconnect():
    rng = random.Random()
    counter = rng.randrange(0x10000)
    flag = create_session_flag(SERVER_IP, SERVER_PORT, counter, devid(), rng)
    rsid = ((rng.randrange(0x10000) & 0xFFFF) << 16) | (counter & 0xFFFF)
    ud = str(random.randrange(10 ** 10, 10 ** 11))
    msg = {
        "header": {"flag": "tdkcloud", "version": "v3.2.0", "command": "p2pconnect",
                   "client": {"id": "app_local", "type": "0", "oem": _device.get("oem", ""), "app": "4053"},
                   "userdata": ud},
        "content": {"devid": devid(), "session-flag": flag,
                    "requ-session-id": rsid, "force-trans": 0,
                    "kcpParam": {"mode": "normal"}, "devTrans": {"monChn": -1},
                    "devType": "normal", "devSubState": "awakened"},
    }
    return flag[-16:], json.dumps(msg, separators=(",", ":"), ensure_ascii=False)


# --------------------------------------------------------------------------- #
# aws-chunked de-chunk (doorbell snapshot upload body)
# --------------------------------------------------------------------------- #
def dechunk_aws(raw):
    out = bytearray()
    i = 0
    nn = len(raw)
    while i < nn:
        j = raw.find(b"\r\n", i)
        if j < 0:
            break
        size_hex = raw[i:j].split(b";", 1)[0].strip()
        try:
            size = int(size_hex, 16)
        except Exception:
            break
        i = j + 2
        if size == 0:
            break
        out += raw[i:i + size]
        i += size + 2
    return bytes(out)


# --------------------------------------------------------------------------- #
# Discovery (HTTPS 443, /mst/query)
# --------------------------------------------------------------------------- #
try:
    with open(DISC_FILE, "rb") as _f:
        _disc_cache["body"] = _f.read()
        _disc_cache["ts"] = time.time()
except Exception:
    pass


def _fetch_real_discovery(method, path, body):
    ip = resolve_a(DISCOVERY_HOST)[0]
    raw = socket.create_connection((ip, 443), timeout=10)
    s = client_ctx().wrap_socket(raw, server_hostname=DISCOVERY_HOST)
    req = (f"{method} {path} HTTP/1.1\r\nHost: {DISCOVERY_HOST}\r\n"
           f"User-Agent: Tdks/1.0\r\nContent-Type: application/json\r\n"
           f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n").encode() + body
    s.sendall(req)
    resp = b""
    while True:
        try:
            d = s.recv(4096)
        except Exception:
            break
        if not d:
            break
        resp += d
    s.close()
    return resp.split(b"\r\n\r\n", 1)[1] if b"\r\n\r\n" in resp else resp


def discovery_response(method, path, body):
    with _disc_lock:
        fresh = _disc_cache["body"] and (time.time() - _disc_cache["ts"] < 3600)
        if not fresh and _runtime_mode == "bootstrap":
            try:
                rb = _fetch_real_discovery(method, path, body)
                if rb and b"server" in rb:
                    _disc_cache["body"] = rb
                    _disc_cache["ts"] = time.time()
                    try:
                        with open(DISC_FILE, "wb") as _f:
                            _f.write(rb)
                    except Exception:
                        pass
                    log("discovery captured from real cloud and cached")
                    _maybe_complete_bootstrap()
            except Exception as e:
                log(f"discovery real fetch failed: {e!r}")
        rbody = _disc_cache["body"] or b"{}"
    try:
        obj = json.loads(rbody.decode("utf-8"))
        if isinstance(obj.get("content"), dict):
            obj["content"]["query-delay"] = FORCE_QUERY_DELAY_MS
            obj["content"]["re-maxtime"] = 30000
        rbody = json.dumps(obj, separators=(",", ":")).encode("utf-8")
    except Exception:
        pass
    return rbody


def _maybe_complete_bootstrap():
    """Once bootstrap has everything, switch to offline for good (and persist)."""
    global _runtime_mode
    if _runtime_mode != "bootstrap" or not AUTO_OFFLINE:
        return
    if _disc_cache["body"] and _load_shadow_reply() and devid():
        _runtime_mode = "offline"
        try:
            with open(CAPTURED_FILE, "w") as f:
                f.write(str(int(time.time())))
        except Exception:
            pass
        log("BOOTSTRAP COMPLETE: discovery + shadow + device id captured. Now "
            "serving OFFLINE (no more real-cloud contact), and it stays offline "
            "across restarts. You can leave mode=bootstrap.")


def handle_https(raw, addr):
    vlog(f"443 <- connection from {addr[0]}:{addr[1]}")
    peer_name = "(not sent)"

    def remember_sni(_socket, name, _context):
        nonlocal peer_name
        if name:
            peer_name = name if re.fullmatch(r"[A-Za-z0-9._-]{1,253}", name) else "(invalid)"

    # A TCP reachability probe can close without sending a TLS ClientHello.
    # Do not report that as a certificate rejection.
    try:
        raw.settimeout(8)
        first = raw.recv(1, socket.MSG_PEEK)
        if not first:
            vlog(f"443 TCP connection closed before TLS peer={addr[0]}")
            raw.close()
            return
    except OSError as e:
        vlog(f"443 connection closed before TLS peer={addr[0]} error={type(e).__name__}")
        raw.close()
        return
    try:
        conn = server_ctx(tls12_only=True, on_sni=remember_sni).wrap_socket(
            raw, server_side=True)
    except Exception as e:
        log(f"443 TLS handshake failed peer={addr[0]} sni={peer_name} "
            f"tls_record={first[0] == 0x16} "
            f"error={type(e).__name__}: {e}")
        raw.close()
        return
    vlog(f"443 TLS established peer={addr[0]} sni={peer_name} "
         f"version={conn.version()}")
    try:
        conn.settimeout(8)
        data = b""
        while b"\r\n\r\n" not in data and len(data) < 16384:
            chunk = conn.recv(4096)
            if not chunk:
                break
            data += chunk
        head = data.split(b"\r\n\r\n", 1)
        if len(head) != 2:
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")
            return
        hdrs = head[0].decode("latin1")
        cl = 0
        for ln in hdrs.split("\r\n"):
            if ln.lower().startswith("content-length:"):
                cl = int(ln.split(":", 1)[1].strip())
        body = head[1]
        while len(body) < cl and len(body) < 4194304:
            chunk = conn.recv(4096)
            if not chunk:
                break
            body += chunk
        reqline = hdrs.split("\r\n", 1)[0]
        parts = reqline.split(" ")
        method, path = (parts[0], parts[1]) if len(parts) >= 2 else ("POST", "/")
        vlog("443 HTTP: " + reqline)

        if method in ("PUT", "POST") and "/mst/" not in path:
            # fake-S3: the monitor uploads the doorbell snapshot here on a call.
            import hashlib
            try:
                os.makedirs(UPLOADS, exist_ok=True)
                img = dechunk_aws(body) if "aws-chunked" in hdrs.lower() else body
                with open(LAST_JPG, "wb") as f:
                    f.write(img)
                etag = hashlib.md5(body).hexdigest()
                log(f"443 snapshot saved {len(img)}B -> uploads/last.jpg (jpeg={img[:3].hex()})")
            except Exception as e:
                etag = "0" * 32
                log(f"443 snapshot save failed: {e!r}")
            flag_ring("S3-PUT", f"{method} bytes={len(body)}")
            conn.sendall(
                b'HTTP/1.1 200 OK\r\nETag: "' + etag.encode()
                + b'"\r\nx-amz-request-id: 00000000FAKE\r\n'
                + b'Content-Length: 0\r\nConnection: close\r\n\r\n')
            return

        rbody = b"{}"
        if "/mst/" in path:
            try:
                rbody = discovery_response(method, path, body)
            except Exception as e:
                log(f"443 discovery failed: {e!r}")
        conn.sendall(
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
            + str(len(rbody)).encode() + b"\r\nConnection: close\r\n\r\n" + rbody)
    except Exception as e:
        vlog(f"443 read error: {e!r}")
    finally:
        try:
            conn.close()
        except Exception:
            pass


# --------------------------------------------------------------------------- #
# MQTT: offline (fake) emulation
# --------------------------------------------------------------------------- #
def _detect_alarm(topic, payload):
    try:
        pj = json.loads(payload.decode("utf-8", "replace"))
        cmd = (pj.get("header", {}) or {}).get("command", "")
        if cmd == "p2pconnect":
            content = pj.get("content") or {}
            result = content.get("result") or {}
            code = result.get("code") if isinstance(result, dict) else None
            port = content.get("loc-udpport")
            log("mqtt <- p2pconnect response " + json.dumps({
                "code": str(code) if str(code).lstrip("-").isdigit() else None,
                "has_local_ip": bool(content.get("loc-ip")),
                "local_udp_port": int(port) if str(port).isdigit() else None,
                "has_public_peer": bool(content.get("pub-ip") and content.get("pub-udpport")),
                "has_relay_peer": bool(content.get("utd-pub-ip") and content.get("utd-pub-udpport")),
            }, sort_keys=True))
    except Exception:
        cmd = ""
    ptxt = payload.decode("utf-8", "replace") if payload else ""
    is_alarm = bool(ALARM_EVENT_RE.search(ptxt))
    if (is_alarm or "report" in (cmd or "").lower()
            or "alarm" in (topic or "").lower()):
        flag_ring("MQTT-ALARM", f"cmd={cmd!r} topic={topic!r}")
        return
    if looks_like_ring(cmd) or looks_like_ring(topic) or looks_like_ring(ptxt):
        flag_ring("MQTT", f"cmd={cmd!r} topic={topic!r}")


def handle_mqtt_fake(raw, addr):
    log(f"mqtt <- connection from {addr[0]}:{addr[1]} (offline)")
    _note_device_ip(addr[0])
    try:
        conn = server_ctx().wrap_socket(raw, server_side=True)
    except Exception as e:
        log(f"mqtt TLS handshake failed peer={addr[0]} error={type(e).__name__}: {e}")
        raw.close()
        return
    try:
        conn.settimeout(10)
        # TCP/TLS is a byte stream. A recv may contain a partial MQTT packet
        # or several packets, so consume exactly one complete frame at a time.
        buf = _read_mqtt_packet(conn)
        if not buf or (buf[0] >> 4) != 1:
            return
        info = parse_mqtt_connect(buf[_skip_rl(buf):])
        vlog("mqtt CONNECT: " + str(info))
        conn.sendall(bytes([0x20, 0x02, 0x00, 0x00]))  # CONNACK accepted
        log("mqtt -> CONNACK accepted")
        mark_reconnect()
        injected = False
        last_p2p = 0.0
        while True:
            # TLS may already have decrypted bytes buffered even when the
            # underlying socket is not readable. Poll to service wake requests.
            if conn.pending() or select.select([conn], [], [], 0.5)[0]:
                more = _read_mqtt_packet(conn)
                if more is None:
                    break
            else:
                more = None
            if more is not None:
                if not more:
                    break
                t = more[0] >> 4
                if t == 8:  # SUBSCRIBE -> SUBACK granting QoS1 (as the real cloud)
                    start = _skip_rl(more)
                    pid = more[start:start + 2]
                    topics = parse_subscribe_topics(more)
                    for tp in topics:
                        learn_devid(tp)
                    conn.sendall(bytes([0x90]) + enc_rl(2 + len(topics)) + pid + bytes([0x01]) * len(topics))
                    vlog("mqtt SUBACK (QoS1)")
                elif t == 12:  # PINGREQ
                    conn.sendall(bytes([0xd0, 0x00]))
                elif t == 3:  # PUBLISH from device
                    topic, payload = parse_publish(more)
                    learn_devid(topic)
                    vlog(f"mqtt PUBLISH <- topic={topic!r} {dump(payload)}")
                    # PUBACK for QoS1 publishes
                    if PUBACK and ((more[0] >> 1) & 0x03) > 0:
                        try:
                            pi = 1
                            while more[pi] & 0x80:
                                pi += 1
                            pi += 1
                            tlen = (more[pi] << 8) | more[pi + 1]
                            pid = more[pi + 2 + tlen: pi + 4 + tlen]
                            if len(pid) == 2:
                                conn.sendall(bytes([0x40, 0x02]) + pid)
                        except Exception:
                            pass
                    _detect_alarm(topic, payload)
                    # IoT provisioning replies
                    if topic and topic.startswith("tdk/iot/thing/update/") and devid():
                        try:
                            rid = json.loads(payload.decode("utf-8", "replace")).get("requestId", "")
                        except Exception:
                            rid = ""
                        rep = json.dumps({"code": 0, "message": "success", "method": "register",
                                          "requestId": rid or "register_%d" % int(time.time() * 1000),
                                          "timestamp": int(time.time() * 1000)}, separators=(",", ":"))
                        conn.sendall(mk_publish("tdk/iot/thing/get/" + devid(), rep))
                    elif topic and topic.startswith("tdk/iot/shadow/update/") and devid():
                        shrep = _load_shadow_reply()
                        if shrep:
                            shrep = copy.deepcopy(shrep)
                            _shadow_delta_guard(shrep)
                            if isinstance(shrep, dict):
                                shrep["timestamp"] = int(time.time() * 1000)
                            rep = json.dumps(shrep, separators=(",", ":"), ensure_ascii=False)
                            log("mqtt -> shadow/get reply (captured shadow) sent")
                        else:
                            rep = json.dumps({"code": 0, "message": "ok", "method": "getshdw",
                                              "payload": {"state": {"desired": {}}}}, separators=(",", ":"))
                            log("mqtt -> shadow/get empty reply (no captured shadow yet)")
                        conn.sendall(mk_publish("tdk/iot/shadow/get/" + devid(), rep))
                    # register-reply (keeps the monitor registered/operational)
                    if not injected and payload and b'"register"' in payload and devid():
                        injected = True
                        try:
                            ud = json.loads(payload.decode("utf-8", "replace"))["header"]["userdata"]
                        except Exception:
                            ud = str(int(time.time()))
                        conn.sendall(mk_publish(f"{devid()}/ust/json", build_register_reply(ud)))
                        log("mqtt -> register-reply injected")
                        mark_reconnect()
            # one p2pconnect push per connection while a wake window is active (video)
            if injected and devid() and should_inject_p2p(last_p2p):
                try:
                    _, p2p = build_p2pconnect()
                    conn.sendall(mk_publish(f"{devid()}/ust/json", p2p))
                    last_p2p = time.time()
                    log("mqtt -> p2pconnect injected")
                except Exception as e:
                    log(f"mqtt p2pconnect inject failed: {e!r}")
                    break
    except Exception as e:
        vlog(f"mqtt error: {e!r}")
    finally:
        try:
            conn.close()
        except Exception:
            pass


# --------------------------------------------------------------------------- #
# MQTT: bootstrap (transparent proxy to the real cloud + capture)
# --------------------------------------------------------------------------- #
def _connect_real_broker(port):
    last = None
    for ip in resolve_a(BROKER_HOST):
        try:
            raw = socket.create_connection((ip, port), timeout=8)
            s = client_ctx().wrap_socket(raw, server_hostname=BROKER_HOST)
            log(f"proxy -> real broker OK {ip}:{port} tls={s.version()}")
            return s
        except Exception as e:
            last = e
    raise RuntimeError(f"real broker unreachable: {last!r}")


def _capture_shadow(payload):
    """During bootstrap, capture the shadow the real cloud sends and store it
    rewritten so the snapshot upload later targets us."""
    obj = _rewrite_shadow(payload)
    if obj is None:
        return
    try:
        with open(SHADOW_FILE, "w") as f:
            json.dump({"shadow_reply": obj}, f, ensure_ascii=False)
        log("shadow captured from real cloud (serverHost rewritten to us)")
        _maybe_complete_bootstrap()
    except Exception as e:
        log(f"shadow capture save failed: {e!r}")


def handle_mqtt_proxy(raw, addr):
    try:
        port = raw.getsockname()[1]
    except Exception:
        port = 1884
    log(f"mqtt <- connection from {addr[0]}:{addr[1]} (bootstrap proxy)")
    _note_device_ip(addr[0])
    try:
        mon = server_ctx().wrap_socket(raw, server_side=True)
    except Exception as e:
        log(f"mqtt TLS FAILED: {e!r}")
        raw.close()
        return
    try:
        real = _connect_real_broker(port)
    except Exception as e:
        log(f"no real broker ({e!r}); closing")
        try:
            mon.close()
        except Exception:
            pass
        return
    stop = threading.Event()
    wlock = threading.Lock()

    def pump_down():
        try:
            while not stop.is_set():
                pkt = _read_mqtt_packet(real)
                if pkt is None:
                    break
                try:
                    if (pkt[0] >> 4) == 3:
                        topic, payload = parse_publish(pkt)
                        learn_devid(topic)
                        vlog(f"proxy cloud-> topic={topic!r} {dump(payload)}")
                        if topic and topic.startswith("tdk/iot/shadow/get/"):
                            _capture_shadow(payload)
                except Exception:
                    pass
                with wlock:
                    mon.sendall(pkt)
        except Exception as e:
            vlog(f"proxy pump_down end: {e!r}")
        finally:
            stop.set()

    threading.Thread(target=pump_down, daemon=True).start()
    try:
        while not stop.is_set():
            pkt = _read_mqtt_packet(mon)
            if pkt is None:
                break
            t = pkt[0] >> 4
            if t == 1:
                vlog(f"proxy CONNECT: {parse_mqtt_connect(pkt[_skip_rl(pkt):])}")
            elif t == 8:
                for tp in parse_subscribe_topics(pkt):
                    learn_devid(tp)
            elif t == 3:
                topic, payload = parse_publish(pkt)
                learn_devid(topic)
                _detect_alarm(topic, payload)
            real.sendall(pkt)
    except Exception as e:
        vlog(f"proxy pump_up end: {e!r}")
    finally:
        stop.set()
        for s in (mon, real):
            try:
                s.close()
            except Exception:
                pass


def handle_mqtt(raw, addr):
    if _runtime_mode == "bootstrap":
        return handle_mqtt_proxy(raw, addr)
    return handle_mqtt_fake(raw, addr)


# --------------------------------------------------------------------------- #
# HTTP control API for Home Assistant (port 8099)
# --------------------------------------------------------------------------- #
def _http_reply(c, code, body=b"", ctype="text/plain"):
    try:
        c.sendall(f"HTTP/1.1 {code}\r\nContent-Type: {ctype}\r\n".encode()
                  + b"Content-Length: " + str(len(body)).encode()
                  + b"\r\nConnection: close\r\n\r\n" + body)
    except Exception:
        pass
    try:
        c.close()
    except Exception:
        pass


def opendoor():
    """Open the door with one local /tdkcgi unlock request to the monitor.

    Independent reimplementation of the monitor's local CGI contract (an XML
    envelope POSTed over HTTPS) for interoperability - no cloud and no vendor
    SDK. Needs a device password (DEVICE_PASSWORD) and the monitor's LAN IP
    (MONITOR_IP, else the IP the device last connected from). The monitor only
    answers its CGI while awake, so we wake it and wait for the port first.
    Returns (ok, detail)."""
    import ssl as _ssl
    import urllib.request
    global _wake_until
    pw = DEVICE_PASSWORD
    if not pw:
        return False, "device_password not set"
    if not VIDEO_AUTH_VALID:
        return False, "video_auth_code is invalid"
    host = MONITOR_IP or _device_ip
    if not host:
        return False, "monitor ip unknown (set monitor_ip or wait for the device)"

    # The app uses the device auth code in the header and as the default
    # unlock password. A cloud-issued code is already encoded.
    auth_code = VIDEO_AUTH_CODE or pw
    unlock_password = DOOR_UNLOCK_PASSWORD or auth_code

    # wake the monitor (its CGI port opens on wake / during a call) and wait for it
    _wake_until = time.time() + WAKE_SECONDS
    if not _wait_tcp(host, 443, 12):
        return False, f"monitor {host}:443 not reachable (still asleep?)"

    body = unlock_envelope(auth_code, unlock_password, DOOR_CHANNEL, LOCK_NUMBER,
                           DOOR_PW_SHA256)
    req = urllib.request.Request(f"https://{host}:443/tdkcgi", data=body,
                                 headers={"Content-Type": "application/xml"}, method="POST")
    try:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPSHandler(context=_ssl._create_unverified_context()))
        with opener.open(req, timeout=10) as r:
            resp = r.read().decode("utf-8", "replace")
    except Exception as e:
        log(f"*** OPEN DOOR {host} request failed: {e!r} ***")
        return False, f"request failed: {e!r}"
    m = re.search(r"<error>\s*([0-9-]+)\s*</error>", resp)
    err = m.group(1) if m else "?"
    ok = err == "0"
    log(f"*** OPEN DOOR {host} door={DOOR_CHANNEL} lock={LOCK_NUMBER} -> error={err} ***")
    return ok, f"error={err}"


_stream_busy = threading.Lock()


def handle_stream(c, should_stop=lambda: False):
    """Read one monitor session and mux its live H.264 as MPEG-TS.

    Wakes the monitor, reads a fresh per-session stream key from it over the
    local CGI, opens one LAN session with the clean-room client (qvvideo) and
    muxes the H.264 (plus the monitor's G.711 A-law audio, transcoded to AAC
    when video_audio is on) into MPEG-TS with ffmpeg. The destination is either
    an HTTP viewer or the shared background stream hub."""
    import subprocess
    import os
    import queue
    import select
    if not VIDEO_AUTH_VALID:
        _http_reply(c, "503 Service Unavailable", b"video_auth_code must be 64 hex characters\n")
        return
    if not VIDEO_STREAM_KEY_VALID:
        _http_reply(c, "503 Service Unavailable", b"video_stream_key must be 32 UTF-8 bytes\n")
        return
    if not VIDEO_CREDENTIAL:
        _http_reply(c, "503 Service Unavailable", b"video credentials not set\n")
        return
    host = MONITOR_IP or _device_ip
    if not host:
        _http_reply(c, "503 Service Unavailable", b"monitor ip unknown\n")
        return
    if not _stream_busy.acquire(blocking=False):
        _http_reply(c, "503 Service Unavailable", b"stream busy (one viewer at a time)\n")
        return
    ff = None
    aud_w = None
    stop = {"v": False}
    diagnostics = {"output_bytes": 0}
    ffmpeg_hints = set()
    try:
        try:
            import qvvideo
        except Exception as e:
            _http_reply(c, "503 Service Unavailable",
                        f"video unavailable ({e}); ffmpeg/cryptography missing\n".encode())
            return
        # Send the 200 headers NOW, before waking the monitor. HA's stream
        # worker (libav) times out the HTTP *open* if the response headers are
        # withheld during the ~5-20 s wake, then errors and restarts, re-waking
        # in a loop that never produces a segment. With the headers sent up
        # front the connection stays open and libav simply waits for the
        # MPEG-TS body once the monitor is up. After this point we can no longer
        # send an HTTP error code: on failure we just close (client sees EOF).
        c.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: video/mp2t\r\n"
                  b"Cache-Control: no-cache\r\nConnection: close\r\n\r\n")
        log("*** STREAM request: waking monitor ***")
        if not _wait_tcp(host, STREAM_PORT, 20, should_stop):
            vlog("stream: monitor asleep (no stream port)")
            return
        if not VIDEO_STREAM_KEY and not _wait_tcp(host, 443, 12, should_stop):
            log("stream: monitor CGI port 443 not reachable")
            return
        key = VIDEO_STREAM_KEY or None
        key_error = "no response"
        for _ in range(6):
            if should_stop():
                return
            if key:
                break
            try:
                key = qvvideo.fetch_stream_key(host, VIDEO_CREDENTIAL)
                key_error = "response without key"
            except qvvideo.StreamKeyError as exc:
                key = None
                key_error = str(exc)
                if exc.auth_rejected:
                    break  # Do not retry a rejected credential.
            except Exception as exc:
                key = None
                code = getattr(exc, "code", None)
                reason = getattr(exc, "reason", None)
                if isinstance(code, int):
                    key_error = f"HTTP {code}"
                    if code in (401, 403):
                        break
                elif isinstance(reason, BaseException):
                    key_error = f"{type(exc).__name__}/{type(reason).__name__}"
                    errno = getattr(reason, "errno", None)
                    if isinstance(errno, int):
                        key_error += f" errno={errno}"
                else:
                    key_error = type(exc).__name__
            if key:
                break
            time.sleep(1)
        if not key:
            log(f"stream: could not read stream key (reason={key_error})")
            return
        if not VIDEO_AUDIO:
            # Video-only streams can be packetized immediately. Avoid waiting
            # for FFmpeg's input probing on a live pipe.
            muxer = H264TsMuxer(fps=20)
            if isinstance(c, socket.socket):
                c.settimeout(15)

            def send_video(frame):
                if should_stop():
                    raise OSError("stopped")
                _video_flowing.set()
                packets = muxer.push(frame)
                if packets:
                    c.sendall(packets)
                    diagnostics["output_bytes"] += len(packets)

            reason = qvvideo.stream_media(
                host, VIDEO_CREDENTIAL, key, channel=VIDEO_CHANNEL,
                stream=VIDEO_STREAM, port=STREAM_PORT, on_video=send_video,
                should_stop=lambda: stop["v"] or should_stop(), diagnostics=diagnostics)
            log(f"*** STREAM session ended: {reason} ***")
            return
        audio_on = VIDEO_AUDIO
        aud_w = None
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-fflags", "+genpts",
               "-probesize", "32768", "-analyzeduration", "1000000", "-fpsprobesize", "0"]
        if audio_on:
            aud_r, aud_w = os.pipe()
            # Clean, monotonic timestamps: assign the video PTS from a nominal
            # framerate (+genpts) exactly like the working video-only path, and
            # let the A-law input carry its own sample-clock PTS. Do NOT use
            # -use_wallclock_as_timestamps: on a copied H.264 stream it yields
            # non-monotonic DTS that HA's HLS remuxer rejects ("Error muxing
            # stream (Invalid argument)") so the live view never starts.
            # Bound how long the muxer waits for the slower input. A zero
            # limit can buffer indefinitely when a track has no packets yet.
            cmd += ["-thread_queue_size", "512", "-f", "h264", "-framerate", "20", "-i", "pipe:0",
                    "-probesize", "32", "-analyzeduration", "100000",
                    "-thread_queue_size", "512", "-f", "alaw", "-ar", "8000", "-ac", "1",
                    "-i", f"pipe:{aud_r}",
                    "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
                    "-c:a", "aac", "-b:a", "64k", "-ar", "8000", "-max_interleave_delta", "1000000"]
        else:
            cmd += ["-f", "h264", "-framerate", "20", "-i", "pipe:0", "-c", "copy"]
        # -mpegts_flags +resend_headers re-sends PAT/PMT with every keyframe, and
        # -flush_packets 1 pushes each packet out immediately, so HA's stream
        # worker locks onto the program and the first keyframe as soon as they
        # arrive instead of buffering/probing first (shaves the HLS startup lag).
        cmd += ["-f", "mpegts", "-mpegts_flags", "+resend_headers", "-flush_packets", "1",
                "-muxdelay", "0", "-muxpreload", "0", "pipe:1"]
        ff = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, pass_fds=(aud_r,) if audio_on else ())
        if audio_on:
            os.close(aud_r)  # the child owns the read end now

        def _read_ffmpeg_errors():
            # Keep only fixed labels. FFmpeg output can contain input data.
            hints = ((b"invalid data", "invalid_data"),
                     (b"non-existing pps", "missing_pps"),
                     (b"sps unavailable", "missing_sps"),
                     (b"could not find codec parameters", "codec_parameters"),
                     (b"dimensions not set", "dimensions"),
                     (b"error", "ffmpeg_error"),
                     (b"broken pipe", "broken_pipe"))
            try:
                for line in iter(lambda: ff.stderr.readline(4096), b""):
                    lower = line.lower()
                    for marker, label in hints:
                        if marker in lower:
                            ffmpeg_hints.add(label)
            except (OSError, ValueError):
                pass

        threading.Thread(target=_read_ffmpeg_errors, daemon=True).start()

        # Video and audio reach ffmpeg over two separate pipes, each drained by
        # its OWN writer thread fed from a bounded queue. This matters: with a
        # single thread writing both pipes, a large video write that blocks
        # (ffmpeg waiting to interleave audio) would starve the audio pipe, and
        # that cross-pipe stall deadlocks ffmpeg and hangs the session, holding
        # the single-viewer lock forever. Independent writers break the cycle;
        # the queues drop their oldest item when full so the monitor reader is
        # never blocked indefinitely.
        vq = queue.Queue(maxsize=240)
        aq = queue.Queue(maxsize=400) if audio_on else None

        def _enqueue(q, b):
            try:
                q.put_nowait(b)
            except queue.Full:
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
                try:
                    q.put_nowait(b)
                except queue.Full:
                    pass

        def _pipe_writer(q, write_one):
            while True:
                try:
                    b = q.get(timeout=0.5)
                except queue.Empty:
                    if stop["v"]:
                        break
                    continue
                if b is None:
                    break
                try:
                    write_one(b)
                except Exception as exc:
                    diagnostics["pipe_error"] = type(exc).__name__
                    stop["v"] = True
                    break

        def _write_video(b):
            ff.stdin.write(b)
            ff.stdin.flush()

        def _write_audio_clock():
            # Keep the A-law input clock moving if the monitor sends no audio.
            pending = bytearray()
            tick = time.monotonic()
            while not stop["v"]:
                try:
                    while True:
                        block = aq.get_nowait()
                        if block is None:
                            return
                        pending.extend(block)
                except queue.Empty:
                    pass
                if len(pending) > 8000:
                    del pending[:-8000]
                block = bytes(pending[:160])
                del pending[:160]
                block = block.ljust(160, b"\xd5")
                try:
                    os.write(aud_w, block)
                except OSError:
                    stop["v"] = True
                    return
                tick += 0.02
                delay = tick - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
                else:
                    tick = time.monotonic()

        threading.Thread(target=_pipe_writer, args=(vq, _write_video), daemon=True).start()
        if audio_on:
            threading.Thread(target=_write_audio_clock, daemon=True).start()

        def feed():
            def on_video(b):
                if stop["v"] or should_stop():
                    raise OSError("stopped")
                _video_flowing.set()
                _enqueue(vq, b)

            def on_audio(b):
                global _last_audio_at
                if stop["v"] or aq is None:
                    return
                _last_audio_at = time.monotonic()
                _enqueue(aq, b)
            try:
                reason = qvvideo.stream_media(
                    host, VIDEO_CREDENTIAL, key,
                    channel=VIDEO_CHANNEL, stream=VIDEO_STREAM, port=STREAM_PORT,
                    on_video=on_video, on_audio=on_audio if audio_on else None,
                    should_stop=lambda: stop["v"] or should_stop(), diagnostics=diagnostics)
                log(f"*** STREAM session ended: {reason} ***")
            except Exception as e:
                diagnostics["feed_error"] = type(e).__name__
            finally:
                stop["v"] = True
                vq.put(None)
                if aq is not None:
                    aq.put(None)

        threading.Thread(target=feed, daemon=True).start()
        # Read ffmpeg's MPEG-TS with a stall watchdog: select so the read never
        # blocks forever, and if ffmpeg produces nothing for a while the session
        # is wedged, so stop it and let the finally free the single-viewer lock.
        stall = 0.0
        while not stop["v"] and not should_stop():
            r, _, _ = select.select([ff.stdout], [], [], 1.0)
            if not r:
                stall += 1.0
                if stall >= 20.0:
                    vlog("stream stalled (no ffmpeg output for 20s); stopping")
                    break
                continue
            stall = 0.0
            chunk = ff.stdout.read1(65536)
            if not chunk:
                break
            try:
                c.sendall(chunk)
                diagnostics["output_bytes"] += len(chunk)
            except Exception:
                break
    except Exception as e:
        vlog(f"handle_stream error: {e!r}")
    finally:
        stop["v"] = True
        _video_flowing.clear()
        if ff and not diagnostics["output_bytes"]:
            snapshot = dict(diagnostics)
            if "packet_types" in snapshot:
                snapshot["packet_types"] = snapshot["packet_types"].copy()
            snapshot["ffmpeg_exit"] = ff.poll()
            snapshot["ffmpeg_hints"] = sorted(ffmpeg_hints.copy())
            log("stream: no output diagnostics=" + json.dumps(snapshot, sort_keys=True))
        try:
            if ff:
                ff.kill()
        except Exception:
            pass
        if aud_w is not None:
            try:
                os.close(aud_w)
            except Exception:
                pass
        try:
            c.close()
        except Exception:
            pass
        _stream_busy.release()
        log("*** STREAM closed ***")


def manage_video():
    """Own one shared session while a viewer or a bounded preview needs it."""
    if not VIDEO_CREDENTIAL or not VIDEO_AUTH_VALID or not VIDEO_STREAM_KEY_VALID:
        return
    while True:
        if not video_wanted() or not (MONITOR_IP or _device_ip):
            _video_requested.wait(0.5)
            _video_requested.clear()
            continue
        sink = HubSink(_stream_hub)
        try:
            handle_stream(sink, should_stop=lambda: not video_wanted())
        except Exception as exc:
            log(f"video manager error: {type(exc).__name__}")
        finally:
            # Keep waiting viewers attached during wake failures. After a
            # completed stream, reconnect them to the new TS generation.
            if sink.sent_data:
                _stream_hub.end()
        if video_wanted():
            _video_requested.wait(3 if sink.sent_data else 8)
            _video_requested.clear()


def handle_hub_stream(c):
    """Serve a subscriber to the shared, on-demand monitor session."""
    if not VIDEO_CREDENTIAL or not VIDEO_AUTH_VALID or not VIDEO_STREAM_KEY_VALID:
        _http_reply(c, "503 Service Unavailable", b"video credentials not configured\n")
        return
    client = _stream_hub.subscribe()
    _video_requested.set()
    try:
        c.settimeout(15)
        c.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: video/mp2t\r\n"
                  b"Cache-Control: no-cache\r\nConnection: close\r\n\r\n")
        while True:
            try:
                chunk = client.get(timeout=1)
            except queue.Empty:
                # Detect a viewer that closed before the first frame arrived.
                readable, _, _ = select.select([c], [], [], 0)
                if readable:
                    break
                continue
            if chunk is None:
                break
            c.sendall(chunk)
    except OSError:
        pass
    finally:
        _stream_hub.unsubscribe(client)
        c.close()


def control_http(port=8099):
    global _wake_until
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((CONTROL_BIND, port))
    srv.listen(8)
    log(f"control HTTP on {CONTROL_BIND}:{port} "
        f"({'token required' if CONTROL_TOKEN else 'NO TOKEN: anyone who can reach it can open the door'})")
    while True:
        try:
            c, a = srv.accept()
            try:
                req = c.recv(4096) or b""
            except Exception:
                req = b""
            if not authorized(req, CONTROL_TOKEN):
                log(f"control HTTP {a[0]}: refused (missing or wrong token)")
                _http_reply(c, "401 Unauthorized", b"token required\n")
                continue
            # Route on the path only: a query string (e.g. ?token=...) must not select a route.
            first = request_path(req)
            if "/stream.ts" in first or "/stream.m2ts" in first:
                threading.Thread(target=handle_hub_stream, args=(c,), daemon=True).start()
                continue  # the stream thread owns and closes this socket
            if "/ring" in first:
                _http_reply(c, "200 OK", b"ON\n" if ring_active() else b"OFF\n")
            elif "/reconnect_age" in first:
                age = int(time.time() - _last_reconnect) if _last_reconnect else 99999
                _http_reply(c, "200 OK", (str(age) + "\n").encode())
            elif "/last.jpg" in first or "/photo" in first:
                try:
                    with open(LAST_JPG, "rb") as f:
                        im = f.read()
                    _http_reply(c, "200 OK", im, "image/jpeg")
                except Exception:
                    _http_reply(c, "404 Not Found")
            elif "/status" in first:
                st = {"mode": _runtime_mode, "configured_mode": MODE,
                      "auto_offline": AUTO_OFFLINE, "dns_server": DNS_SERVER,
                      "devid": devid(), "ring": ring_active(),
                      "reconnect_age": int(time.time() - _last_reconnect) if _last_reconnect else 99999,
                      "have_shadow": bool(_load_shadow_reply()),
                      "have_discovery": bool(_disc_cache["body"]),
                      "server_ip": SERVER_IP,
                      "can_open": bool(DEVICE_PASSWORD),
                      "can_stream": bool(VIDEO_CREDENTIAL) and VIDEO_AUTH_VALID and VIDEO_STREAM_KEY_VALID,
                      "video_always_on": VIDEO_ALWAYS_ON,
                      "video_audio": VIDEO_AUDIO,
                      "video_flowing": _video_flowing.is_set(),
                      "video_hub": _stream_hub.status(),
                      "preview_seconds_left": round(_video_demand.preview_seconds_left()),
                      "audio_age_seconds": round(time.monotonic() - _last_audio_at, 1)
                          if _last_audio_at else None,
                      "monitor_ip": MONITOR_IP or _device_ip}
                _http_reply(c, "200 OK", json.dumps(st).encode(), "application/json")
            elif "/open" in first:
                ok, detail = opendoor()
                _http_reply(c, "200 OK" if ok else "503 Service Unavailable",
                            (("OK " if ok else "FAIL ") + detail + "\n").encode())
            elif "/wake" in first:
                if not VIDEO_CREDENTIAL or not VIDEO_AUTH_VALID or not VIDEO_STREAM_KEY_VALID:
                    _http_reply(c, "503 Service Unavailable", b"video credentials not configured\n")
                    continue
                request_video_preview()
                log(f"*** WAKE (HTTP {a[0]}): window {WAKE_SECONDS}s ***")
                _http_reply(c, "200 OK", b"OK\n")
            else:
                _http_reply(c, "404 Not Found")
        except Exception as e:
            vlog(f"control_http error: {e!r}")
            time.sleep(1)


def wake_watcher():
    global _wake_until
    while True:
        try:
            if os.path.exists(WAKE_FILE):
                os.remove(WAKE_FILE)
                request_video_preview()
                log(f"*** WAKE requested (file): window {WAKE_SECONDS}s ***")
        except Exception:
            pass
        time.sleep(1)


# --------------------------------------------------------------------------- #
def _discovery_config():
    """What the Supervisor hands to the integration (stays inside Home Assistant)."""
    loopback = CONTROL_BIND.startswith("127.") or CONTROL_BIND == "localhost"
    cfg = {"host": "127.0.0.1" if loopback else SERVER_IP, "port": 8099}
    if CONTROL_TOKEN:
        cfg["token"] = CONTROL_TOKEN
    return cfg


def _announce_discovery():
    """Tell the Supervisor about us so the golmar_local integration is offered
    automatically (no manual host/port). No-op outside a Supervisor add-on."""
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        return
    import urllib.request
    payload = json.dumps(
        {"service": "golmar_local", "config": _discovery_config()}
    ).encode()
    req = urllib.request.Request(
        "http://supervisor/discovery",
        data=payload,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        urllib.request.urlopen(req, timeout=5)
        log("announced discovery to Supervisor (integration offered automatically)")
    except Exception as e:
        log(f"discovery announce skipped: {e!r}")


def serve(port, handler):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("0.0.0.0", port))
    except OSError as e:
        log(f"FATAL: cannot bind port {port} ({e}). Something else is using it. "
            "Port 443 must be free on this host (the device hard-codes it). Free "
            "it, or run the emulator on a dedicated IP (see standalone/).")
        raise
    s.listen(16)
    log(f"listening on 0.0.0.0:{port}")
    while True:
        c, a = s.accept()
        threading.Thread(target=handler, args=(c, a), daemon=True).start()


def main():
    global _runtime_mode
    os.makedirs(DATA, exist_ok=True)
    if MODE == "bootstrap" and AUTO_OFFLINE and os.path.exists(CAPTURED_FILE):
        _runtime_mode = "offline"
    # If everything is already captured (e.g. data restored from a backup),
    # go straight to offline without ever contacting the cloud.
    _maybe_complete_bootstrap()
    log("=== golmar-local-cloud emulator started ===")
    log(f"mode={_runtime_mode} (configured={MODE}) devid={devid() or '(not learned yet)'} "
        f"server_ip={SERVER_IP} discovery_host={DISCOVERY_HOST} broker_host={BROKER_HOST}")
    if _runtime_mode == "bootstrap":
        log("BOOTSTRAP: proxying to the real cloud to capture discovery+shadow. "
            "Reconnect the monitor and make one test call; capture then completes "
            "and it switches to OFFLINE automatically.")
    _announce_discovery()
    threading.Thread(target=wake_watcher, daemon=True).start()
    threading.Thread(target=control_http, daemon=True).start()
    threading.Thread(target=manage_video, daemon=True).start()
    threading.Thread(target=serve, args=(1884, handle_mqtt), daemon=True).start()
    threading.Thread(target=serve, args=(1882, handle_mqtt), daemon=True).start()
    serve(443, handle_https)


if __name__ == "__main__":
    main()
