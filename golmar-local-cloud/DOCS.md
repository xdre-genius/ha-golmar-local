# Golmar Local Cloud (add-on)

Local emulator of the Golmar/Quvii cloud for a door station you own. See the
repository [README](https://github.com/hugorobloximinec/ha-golmar-local) and
[setup guide](https://github.com/hugorobloximinec/ha-golmar-local/blob/main/docs/SETUP.md)
for the full picture; this page documents the add-on options only.

> Not affiliated with Golmar/Quvii. Ships no device data. Use only with your own
> hardware. See the repository's `docs/LEGAL.md`.

## Before starting

Make the monitor's DNS resolve the vendor cloud to your Home Assistant host IP.
Two ways:

- **Easiest (no AdGuard/Pi-hole):** set `dns_server: true` and point the monitor's
  DNS (via your router/DHCP) at the Home Assistant host. The add-on then answers
  the vendor hostnames **and** the cloud object store (AWS S3 / Aliyun OSS, where
  the doorbell snapshot is uploaded on a call) → this host, and forwards the rest.
- **Using AdGuard/Pi-hole:** add rewrites so `golmar.qvcloud.net` and
  `mqttsr1.qvcloud.net` resolve to your host IP. To also receive the call
  **snapshot**, add a rewrite for your device's object-store host (shown in the
  captured shadow as `serverHost`, e.g. `<bucket>.s3.<region>.amazonaws.com`).

The add-on uses host networking and must be able to bind **port 443**.

## Options

| Option | Default | Meaning |
|---|---|---|
| `mode` | `bootstrap` | `bootstrap` = proxy to the real cloud once and capture your device's discovery + shadow; `offline` = fully local. With `auto_offline` (default on) you can just leave it at `bootstrap`. |
| `auto_offline` | `true` | Once discovery + shadow + device id are captured, switch to offline automatically and stay offline across restarts (writes a `.captured` marker). |
| `dns_server` | `false` | Run a built-in DNS that answers the vendor hostnames **and the cloud object store** (AWS S3 / Aliyun OSS, for the call snapshot) → this host, and forwards the rest. Removes the need for AdGuard/Pi-hole rewrites; point your clients' DNS here. Needs port 53. |
| `discovery_host` | `golmar.qvcloud.net` | Hostname the monitor uses for TLS discovery. |
| `broker_host` | `mqttsr1.qvcloud.net` | Hostname of the MQTT broker. |
| `upstream_dns` | `1.1.1.1` | Resolver used **only in bootstrap** to reach the real cloud despite your local DNS rewrite. |
| `oem` | (empty) | Optional OEM string for the P2P video wake. Leave empty unless live video needs it. |
| `server_ip` | (auto) | Force the local IP advertised in the P2P wake. Auto-detected if empty. |
| `force_query_delay_ms` | `15000` | Makes the monitor re-link quickly (needed for on-demand video). |
| `ring_seconds` | `30` | How long the call state stays `ON` after detection. |
| `wake_seconds` | `90` | Seconds to keep the video ready after pressing the wake button. |
| `puback` | `true` | Acknowledge the monitor's QoS1 publishes. |
| `verbose` | `false` | Log full MQTT/HTTP traffic (for debugging). |
| `device_password` | (empty) | **Door open + live video.** Your monitor's **bind code** — the ~8-char code on the device's QR label / shown in the Quvii/G2Call+ app under the device details (not your account password). Leave empty to disable both features. When set, the add-on exposes `/open` and `/stream.ts` and the integration adds an **Open door** button and a **camera**. |
| `video_auth_code` | (empty) | Optional 64-character hexadecimal `out-auth-code` issued by the vendor's cloud for the paired device. When set, it supplies device authentication for video and door opening. Keep it secret. |
| `door_unlock_password` | (empty) | Optional separate unlock password. When empty, the device authentication code is used. Keep it secret. |
| `video_stream_key` | (empty) | Optional 32-byte `data-encode-key` issued for the same paired device, used in place of retrieving a stream key over the local CGI. Leave empty for automatic CGI retrieval. Keep it secret. |
| `monitor_ip` | (auto) | The door station monitor's LAN IP (for the local unlock). Auto-detected from the device's connection if empty. |
| `door_channel` | `1` | Door/channel number passed to the unlock command. |
| `lock_number` | `1` | Lock number passed to the unlock command. |
| `door_password_sha256` | `true` | Hash the body password with SHA-256 (required by most monitors). Set `false` only if yours expects a plain password. |
| `video_channel` | `1` | **Live video.** Camera channel (`idc`) for the live stream. |
| `video_stream` | `2` | Sub-stream selector (`ids`): `2` = "low" (CIF). Try `1` for the main stream. |
| `stream_port` | `34567` | The monitor's local video port (hard-coded on these units; rarely changed). |
| `video_audio` | `false` | Optionally mux the door station's audio (G.711 A-law → AAC). Enable it if your monitor supplies audio continuously; if the stream fails to start, leave it off. |
| `video_always_on` | `false` | Keep one live session open even when nobody is viewing. The add-on reconnects after a stream failure and shares the session with all viewers. This keeps the monitor's media channel occupied. |
| `control_token` | `""` | Shared secret required on **every** control API request (port 8099), as `Authorization: Bearer <token>`, an `X-Golmar-Token` header, or `?token=` (for stream URLs). Empty = no check (previous behaviour). Strongly recommended. |
| `control_bind` | `0.0.0.0` | Address the control API listens on. Set `127.0.0.1` to hide it from the LAN when Home Assistant runs on the same host; the Supervisor discovery then hands the integration `127.0.0.1` and the token automatically. |

> **Door open** is a direct local HTTPS unlock (`/tdkcgi`) to the monitor — no
> cloud, no vendor code. The monitor only answers while awake, so `/open` wakes it
> and waits first (it can take a few seconds). After setting `device_password`,
> **reload the Golmar Local integration** (or restart HA) for the button to appear.
> Without `control_token`, anyone who can reach port 8099 can call `/open`. Set
> `control_token` (and ideally `control_bind: 127.0.0.1`) to lock it down.
>
> **Live video** uses `video_auth_code` when set, or `device_password` otherwise. The add-on reads a per-session
> key from the monitor over its local CGI, opens the monitor's video protocol
> on port `34567` and serves MPEG-TS at `/stream.ts`. The integration exposes a
> **camera**. By default, viewing the camera starts a shared stream, and the
> stream stops once all viewers disconnect. The wake button also prepares the
> stream for `wake_seconds`, after which it stops unless a viewer is connected.
> Set `video_always_on: true` only if you want to keep the monitor's media slot
> occupied continuously. `video_audio: true` transcodes received G.711 A-law
> to AAC for listening. The camera must actually send audio for sound to be
> audible. Video-only MPEG-TS is packaged directly. The image
> includes `ffmpeg` for audio and `cryptography` for the monitor protocol.
> `/status` reports `video_flowing`, `video_hub`, `preview_seconds_left` and
> `audio_age_seconds`. A null audio age means no audio has been received since
> the add-on started. Unmute the player in Home Assistant to listen.

## Typical flow

1. Leave `mode: bootstrap` (default), start, reconnect the monitor's Wi-Fi, make
   one test call.
2. Capture completes and it switches to **offline by itself** (see the log). Check
   `http://<HA-IP>:8099/status`: `mode` is `offline`, `have_discovery` and
   `have_shadow` are `true`, `devid` is set. No more internet contact.

The add-on announces itself, so the **Golmar Local** integration is usually
offered automatically under Settings → Devices & services (no manual host/port).

## Control API (port 8099)

`/ring`, `/last.jpg`, `/reconnect_age`, `/wake`, `/status`, `/open` (door
unlock) and `/stream.ts` (live MPEG-TS) — the last two only when
`device_password` is set. Used by the `golmar_local` integration (and usable from
manual automations or as a Generic Camera / go2rtc source).

When `control_token` is set, every request must carry it (header or `?token=`);
requests without it get `401 Unauthorized`. Requests are routed on the path
only, so the query string cannot select another endpoint.

## Files and Home Assistant paths

| In the add-on | In Home Assistant | Contents |
|---|---|---|
| `/config/config.json` | App configuration folder, `golmar_local_cloud/config.json` (the folder name includes the app ID) | Optional JSON overrides |
| `/config/data/` | The same app configuration folder, `data/` | Captures, snapshots, logs and device state |
| `/ssl/golmar_local_cloud/cert.pem` | `ssl/golmar_local_cloud/cert.pem` | Generated TLS certificate |
| `/ssl/golmar_local_cloud/key.pem` | `ssl/golmar_local_cloud/key.pem` | Private TLS key |
| `/data/options.json` | Managed privately by the Supervisor | Options from the add-on Configuration tab |
| `/config/data/supervisor-options.json` | The same app configuration folder, `data/` | Snapshot of Supervisor options for inspection |

The Supervisor reserves `/data` for private add-on storage. The emulator's
application data is now written to `/config/data`, accessible through the app
configuration share (`app_configs`, formerly `addon_configs`). At first start,
existing application files in the old `/data` are copied there. An existing TLS
pair is copied from `/data` to `/ssl/golmar_local_cloud`. Original files are
retained. A snapshot of the Supervisor's private `options.json` is written to
`data/supervisor-options.json` at each start for inspection. It can contain
secrets. Edits to the snapshot are ignored and replaced at the next start.
Edit options in the Configuration tab or `config.json`, then restart.

The add-on creates `config.json` containing `{}` on first start. The
Configuration tab supplies the defaults; keys in `config.json` override them.
For example, `{"video_audio": false}` disables stream audio. Restart after
editing. Environment variables take precedence when running outside HA.

Use the Samba share app and enable `app_configs` (or `addon_configs` on older
versions) and `ssl` to browse these folders. The app ID prefix varies by
installation. The main Home Assistant `config` share is a different folder.

If TLS preparation fails, check the add-on log. An incomplete or mismatched
pair in `ssl/golmar_local_cloud/` is never overwritten automatically. To
regenerate the pair, stop the add-on, back up and delete both `cert.pem` and
`key.pem` from `ssl/golmar_local_cloud/`, then start the add-on. Once the first
startup has completed, old copies in `/data` will not be imported again. Keep
the `.tls-initialized` file in the app's `data/` folder so regeneration works
as expected. A new pair is generated when the add-on starts.

**Privacy:** data and backups can contain device IDs, cloud credentials and
snapshots. Protect the private key and never publish these files.

### TLS compatibility

The discovery endpoint negotiates TLS 1.2. Generated certificates now explicitly
use server certificate extensions. On startup, an older generated certificate
matching the add-on's previous settings is backed up alongside its key before
replacement. Other certificate pairs are preserved.

A self-signed certificate can still be rejected by a monitor that requires the
vendor's certificate chain. The vendor's public certificate alone cannot be
used to serve TLS without its matching private key. The add-on logs the peer
and requested hostname on handshake failures to help diagnose remaining errors.
Connections closed before a TLS ClientHello are logged separately. Video key
failures report the HTTP status or error type without logging credentials.
MQTT debug logs show payload lengths to avoid exposing credentials and keys.
The video CGI uses a direct LAN connection and waits for the monitor's HTTPS
port before reading the stream key. Network errors include their cause type.
If the CGI replies without a key, diagnostics show only numeric result codes
and XML element names.
