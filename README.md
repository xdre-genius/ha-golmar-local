# ha-golmar-local

**No vendor cloud, no account.** Golmar / Quvii video door stations in Home
Assistant — doorbell events, caller snapshot, live video and door opening, all
served locally from your own network.

Keep a **Golmar ART4HW / G2Call+** video door station (a "Quvii" device) working
**fully offline**, with no dependency on the `*.qvcloud.net` cloud — while still
getting the live video, door opening and a **doorbell push notification with the
caller's snapshot** in Home Assistant.

> ⚠️ **Not affiliated with Golmar or Quvii.** This is an independent
> interoperability project for use with **your own hardware** on **your own
> network**. It ships **no** device data, no credentials, no vendor code and no
> vendor binaries. See [docs/LEGAL.md](docs/LEGAL.md).

> [!CAUTION]
> **Reaching the add-on is equivalent to holding a key to the door.** The control
> API (port `8099`) has no login step by default (set `control_token` and
> `control_bind: 127.0.0.1` to require a secret and hide it from the LAN) — a call to `/open` releases the latch and
> `/stream.ts` returns the live video — and the emulated cloud
> (`443`/`1882`/`1884`) answers any client. The only access control is "is the
> caller on the network". So, before you install:
> - Run it only where you trust every device on the network.
> - Put the monitor (and your IoT gear in general) behind a separate, firewalled
>   VLAN whenever you can.
> - Keep ports `8099`, `443`, `1882`, `1884` and `53` off the public internet —
>   do not forward them on your router.
> - Protect and update your Home Assistant install, and keep the captured `/data`
>   folder and your `device_password` out of anyone else's reach.
>
> If handing that level of door access to everything on your LAN is a problem for
> your situation, this project isn't the right fit. More detail in
> [Security considerations](#security-considerations) and [SECURITY.md](SECURITY.md).

## How this compares

Other good projects already bring **Golmar / Quvii** door stations into Home
Assistant — e.g.
[totoantibes/golmar-quvii-ha](https://github.com/totoantibes/golmar-quvii-ha) and
[pablopr/homeassistant-golmar](https://github.com/pablopr/homeassistant-golmar).
They focus on **opening the door**, and do it well. What this project adds on top:

- **No vendor cloud or account — not even to set up.** The account-based
  integrations sign in with your **Golmar / G2Call+ account** and must reach the
  vendor cloud (at least at setup and for a periodic key refresh). This one
  **emulates that cloud locally**: it touches the internet **once**, during
  bootstrap, and after that needs **no account and no internet** — and it keeps
  working even if the vendor later **shuts the cloud down or changes it**. Your
  Golmar account password is never stored in Home Assistant.
- **Doorbell call events + the caller's snapshot.** You get an `event` on every
  call and the caller's photo as an `image`, captured locally — something the
  others list as "not yet" or don't offer.
- **Live video with the caller's audio**, as a `camera` entity: a clean-room
  local stream, no cloud.
- **Local door opening** as well, like the local-mode projects.

In short: the existing integrations are a great fit if you only want a **local
door button and still have the vendor cloud/account**. Pick this one if you want
the **full doorbell experience** — call event + snapshot + live video + door —
on a device that is **completely independent of the vendor cloud**.

| Capability | This project | Account-based integrations\* |
|---|---|---|
| Open the door locally | ✅ | ✅ (local mode) |
| Needs a Golmar / Quvii **account** | ❌ none | ✅ required |
| Keeps working if the vendor **cloud disappears** | ✅ (after bootstrap) | ❌ breaks at setup/refresh |
| Doorbell **call event** | ✅ | ❌ |
| Caller **snapshot** | ✅ | ❌ |
| **Live video** | ✅ | ❌ |

\* As described by those projects' own READMEs at the time of writing — they're
active, so check them too; features may change.

## Why

These monitors depend on the vendor cloud for discovery, MQTT and the doorbell
snapshot upload. If the cloud goes away (or you simply want a local-only home),
the convenience features stop. This project re-implements, locally, only the
small slice of that cloud the monitor needs, so the device keeps working without
ever talking to the internet.

The physical doorbell (street panel → monitor over the G2+ bus) **always rings**
regardless of any of this — that path is independent of the cloud. What this
project restores is the *digital* side: the call event, the snapshot and video
access in Home Assistant.

## How it works

```
 Street panel ──G2+ bus──> Monitor ────────────────┐  (monitor thinks it has cloud)
                                                   │
   DNS *.qvcloud.net + object store ──rewrite──> Golmar Local Cloud add-on
                                   ├─ 443        TLS discovery (/mst/query)
                                   ├─ 1882/1884  MQTT broker (emulated)
                                   ├─ 443 PUT    fake-S3: receives the snapshot
                                   │             (object-store host, e.g. *.amazonaws.com)
                                   └─ 8099       HTTP control API
                                                   │
   Home Assistant ── golmar_local integration ─────┘
       event (doorbell) · image (snapshot) · binary_sensor (call) · camera (live) · open-door · diagnostics
```

Two pieces, in this one repo:

- **`golmar-local-cloud/`** — a Home Assistant **add-on** (Docker) that runs the
  local-cloud emulator. It needs privileged ports (notably **443**) and its own
  networking, which is why it is an add-on and not part of the integration.
- **`custom_components/golmar_local/`** — a **HACS integration** that talks to the
  add-on's control API and exposes native entities with no YAML: an `event`
  (doorbell), an `image` (caller snapshot), a `binary_sensor` (call in progress),
  a `button` (wake the video channel), an **Open door** button and a **camera**
  (live video) when a device password is set, and diagnostic sensors.

> **Door-opening** and **live video** are both built in: set a `device_password`
> and the add-on sends the monitor a local unlock (`/tdkcgi`) and serves its live
> H.264 (local port `34567`, muxed to MPEG-TS) — both on your LAN, no cloud and no
> vendor code — while the integration adds an **Open door** button and a **camera**
> entity. The live stream reads its per-session key from the monitor over the
> local CGI, so it stays fully offline.

### The key technical points

- The monitor requires the MQTT **SUBACK to grant QoS1** (`0x01`), exactly like
  the real cloud; granting QoS0 stops it from provisioning its IoT subsystem.
- On a call the monitor publishes a `dev-report-alarm-v2` event (**event 19** =
  doorbell) and uploads a JPEG snapshot via an AWS-SigV4 `PUT`. The emulator
  accepts any signature, de-chunks the `aws-chunked` body and serves the image.
- Nothing device-specific is hard-coded. The device id is **learned** from the
  monitor's own MQTT topics, and the discovery blob + IoT shadow are **captured
  from your device** during a one-time *bootstrap*.

## Install (one click)

Add-on repository (the local-cloud emulator):

[![Open your Home Assistant instance and add this add-on repository.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fhugorobloximinec%2Fha-golmar-local)

Integration, via HACS / the **Marketplace**:

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=hugorobloximinec&repository=ha-golmar-local&category=integration)

> These buttons open your Home Assistant and pre-fill the repository; just
> confirm, then install the add-on / add the integration from there.

## Quick start

You install **two** parts, in this order: the **add-on** (the local cloud) and
the **integration** (the Home Assistant entities).

1. **Install the add-on.** Use the add-on button above (or Add-on Store → ⋮ →
   Repositories → add this repo's URL), then install **Golmar Local Cloud**.
   Don't start it yet.
2. **Redirect the vendor hostnames** `golmar.qvcloud.net` and
   `mqttsr1.qvcloud.net` to your **Home Assistant host IP** — via your own DNS
   (AdGuard Home / Pi-hole / router), or the add-on's built-in DNS
   (`dns_server: true`).
3. **For door + video, set `device_password`** in the add-on options to your
   monitor's **bind code** — the ~8-character code on its QR label, also shown in
   the Quvii / G2Call+ app under the device details (it is *not* your account
   password). This single value enables **both** the **Open door** button and the
   live **camera**. Skip it if you only want the doorbell + snapshot.
4. **Start the add-on** (default `mode: bootstrap`), then **power-cycle the door
   station once** (cut its power ~10 s and back). It re-provisions against the
   add-on, which captures your device's data and **switches to offline by itself**
   (and stays offline across restarts). A Wi-Fi/MQTT reconnect is *not* enough —
   it needs a real boot. Make a test call to confirm.
5. **Add the Golmar Local integration** (HACS / Marketplace button above). It is
   usually **offered automatically** (the add-on announces itself); otherwise add
   it and point it at your HA host IP + port `8099`. If you set `device_password`
   *after* adding it, **reload the integration** so the camera and door button
   appear.

**What you get** in Home Assistant, all local and cloud-free:

| Entity | What it does |
|---|---|
| `event` — doorbell | fires on every call; pair it with HA's doorbell notifications |
| `image` — snapshot | the caller's photo, fetched on each call |
| `camera` — live | live video on demand (wakes the monitor while you watch) |
| `button` — open door | releases the latch with a local command |
| `binary_sensor` + sensors | call state, mode, reconnect age, device id |

> The **camera** and **open-door** entities appear only when `device_password`
> is set. Both talk LAN-direct to the monitor and are clean-room reimplementations
> — no vendor code.

Can't free port 443 on the HA host, or prefer a dedicated LAN IP (e.g. a NAS)?
Use the standalone deployment: **[standalone/](standalone/README.md)**.

Full, step-by-step instructions: **[docs/SETUP.md](docs/SETUP.md)**.

## Status / scope

- Reverse-engineered and tested against **ART4HW / G2Call+**. Other Quvii models
  or firmware versions may differ (event codes, topics, cert behaviour). Treat as
  **experimental** and report what you find.
- The live-video and local door-open paths talk **LAN-direct** to the monitor
  (ports `34567` / `443`), reimplemented clean-room; the local-cloud emulation
  (doorbell event + snapshot + MQTT) is separate. All of it is local, no cloud.

## Security considerations

This project is **local-first and trusts your LAN**, like Home Assistant itself.
A few things you must know:

- **The control API (port `8099`) is unauthenticated unless you set `control_token`.**
  With `control_bind: 127.0.0.1` it is not reachable from the LAN at all. It exposes `/open` (which
  **unlocks your door**), `/stream.ts` (live video) and `/last.jpg`. Anyone who
  can reach that port on your HA host can open the door and watch the video. The
  emulated discovery/MQTT (`443`/`1882`/`1884`) and the snapshot upload accept any
  caller too. **Never expose these ports to the internet** (no port-forwarding),
  and keep the door station and the add-on on a trusted network — ideally a
  firewalled VLAN.
- **The device is redirected away from the vendor cloud** and made to trust a
  certificate generated on your own instance; your network becomes the trust
  boundary.
- **Captured data is sensitive.** Bootstrap stores your device's discovery blob
  and IoT shadow in the add-on's `/config/data`; these hold device identifiers and may
  hold cloud credentials. Keep that private — don't commit or share it (the
  repo's `.gitignore` already excludes it). `device_password` (your bind code) is
  a secret too.
- **Experimental, reverse-engineered, no warranty** — it bypasses the vendor's
  cloud security model; use it at your own risk on your own hardware.

See [SECURITY.md](SECURITY.md) for the full trust model and how to report issues.

## License

[Apache-2.0](LICENSE).
