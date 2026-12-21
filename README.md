# TETRA PULSE DASHBOARD
### Independent monitoring & SDS messaging add-on for Nexus-BS 0.1.80 · DG7ABL

> **Experimental amateur-radio project — AS IS — NO SUPPORT.**
> This is an independent, unofficial add-on. It is not affiliated with Nexus-BS, TetraPack, BrandMeister, RadioID or Motorola. No support, warranty, maintenance schedule or compatibility guarantee is offered. Use at your own risk, only with authorised radio systems and your own authorised subscribers.

## Overview

TETRA PULSE is a compact, responsive web dashboard for a working Nexus-BS station on a Raspberry Pi or Debian-based Linux host. It runs under a separate, unprivileged service account, consumes Nexus's existing localhost dashboard interfaces, and provides an optional controlled SDS messenger. **It does not replace, patch, configure, compile, start, stop or restart Nexus-BS.** It does not open the SDR, SPI or I²S devices. Sending an SDS explicitly requests radio activity through Nexus; monitoring alone sends no radio commands.

### Screenshots from the running field prototype

The following screenshots were provided by DG7ABL from the installed prototype. They show the earlier live dashboard and SDS dialog. The standalone release in this repository is a newly packaged implementation of the same concept; its layout and some details differ. The screenshots are **not** evidence of a hardware test of this repository's release.

![TETRA PULSE dashboard field prototype](docs/dashboard-prototype.webp)

![SDS messenger field prototype](docs/sds-prototype.webp)

## Features and status

| Feature | Release functionality |
|---|---|
| Live network | TetraPack/Brew connection status and duration **since observation**; local radio and call counts |
| Registered radios | ISSI, group affiliations, registration/last-seen timestamps, relative SDR dBFS and indicator bars |
| Identity | Local CSV contact overrides; optional RadioID name/callsign resolution through Nexus's existing endpoint, with in-memory cache |
| Talkgroups | Operator-supplied local CSV labels (e.g. authorised BrandMeister TG list); numeric fallback. No bundled database or automatic BrandMeister import |
| RF monitor | Configured TX/RX frequencies, duplex spacing, logical TX carrier permission and RX local-call indicator, timeslots 1–4 |
| Cell | MCC, MNC, Location Area, Colour Code when Nexus supplies them |
| Calls | Active speaker/source, destination, timeslot, elapsed duration; local-source direction is inferred, not proof of actual routing |
| Last Heard | Searchable recent voice/SDS metadata from Nexus |
| Station | Nexus and host uptime, CPU load/temperature, RAM, SDR name, observed warnings/errors, systemd restart counter |
| SDS/GPS | Observed outbound SDS metadata from available Nexus logs; a limited heuristic marks candidates only — no decoded GPS fix, map, or verified coordinates |
| Messenger | Optional single-recipient text send; explicit own-ISSI allowlist, registered-radio check, password, send confirmation, request throttling, quick messages; outgoing history in RAM |

## Requirements

- A working **Nexus-BS v0.1.80** station and the original local dashboard reachable at `http://127.0.0.1:8080`.
- Raspberry Pi 4/5 or Debian-based Linux with `systemd`, Python 3 and the distro's `python3-websocket` module. This release's installer has been checked statically; no hardware deployment of this exact release is claimed.
- The current implementation requires the local Nexus API to be readable without session authentication. It does not bypass authentication. If the existing dashboard requires login or exposes a different API, the installer refuses to continue; **do not disable security to install this add-on**.
- Available port 8082 by default; the installer asks for a specific bind address and port. Existing TETRA PULSE prototypes on port 8081 can remain running.
- Use authorised spectrum, a licensed station where applicable, and a trusted private network. Do not expose either dashboard directly to the Internet.

## Installation (fresh standalone add-on)

Inspect the source before running the installer. Run on the Pi that already operates Nexus-BS:

```bash
sudo apt install python3-websocket git
git clone https://github.com/dg7abl/TETRA-PULSE-Dashboard.git
cd TETRA-PULSE-Dashboard
sudo bash install.sh
```

The installer checks Nexus's snapshot endpoint and the selected local bind address/port. It asks for optional RadioID resolution and SDS messaging. Default bind is `127.0.0.1` and port `8082`. SDS is disabled unless explicitly enabled. If enabled, enter only the ISSIs of your own authorised radios and choose a new password (at least 10 characters).

For default localhost binding, use an SSH tunnel from your computer:

```bash
ssh -L 8082:127.0.0.1:8082 your-user@your-pi
```

Open <http://127.0.0.1:8082/> in your browser. Alternatively, explicitly choose your Pi's private LAN IPv4 address at install time and open `http://<your-pi-ip>:8082/`. A direct LAN HTTP connection is not encrypted; use the SSH tunnel for the messenger whenever feasible.

Only new add-on paths are created:

- Application: `/opt/tetra-pulse-addon/`
- Configuration: `/etc/tetra-pulse-addon/` (root-owned, restricted service-group access)
- `tetra-pulse-addon.service`, account `tetrapulseaddon`

The fresh installer does **not** overwrite existing app paths or services; a conflicting port or existing installation causes it to stop. If the initial health check fails, it removes its newly created program/ configuration/unit and stops only the add-on; a dedicated account may remain. It never writes `/etc/nexus-bs`, `/opt/nexus-bs`, or the Nexus service units.

### Optional contact and TG CSVs

Copy the supplied templates, replace example values with your own permitted data, and set restrictive permissions. Column names are `issi,callsign,name` and `tg,name` respectively:

```bash
sudo install -o root -g tetrapulseaddon -m 0640 contacts.example.csv /etc/tetra-pulse-addon/contacts.csv
sudo install -o root -g tetrapulseaddon -m 0640 talkgroups.example.csv /etc/tetra-pulse-addon/talkgroups.csv
sudo nano /etc/tetra-pulse-addon/contacts.csv
sudo nano /etc/tetra-pulse-addon/talkgroups.csv
```

Local texts override lookup results; absent records remain numeric. Automatic RadioID lookup is opt-in and forwards observed IDs to the Nexus RadioID endpoint, which may query radioid.net. No credentials, real station settings, private GPS data or subscriber databases are included in this repository.

### SDS messenger

The add-on uses the existing Nexus dashboard WebSocket `/ws`, with the direct `sds` command (`dest_issi`, `message`). It allows only explicitly configured, currently registered individual ISSIs, a maximum of 140 UTF-8 bytes and a single send per confirmation. The password is stored as a salted scrypt hash locally. Same-origin JSON and custom header guards, password attempt throttling and send throttling are enforced server-side. The original Nexus dashboard's authentication remains independent; protecting this add-on does not protect the Nexus dashboard itself. The browser reports **request submitted**, not delivered. The recent outgoing history is password-protected and lost at add-on restart. No incoming-text decoding or delivery confirmation is claimed.

### Status and removal

```bash
systemctl status tetra-pulse-addon.service
sudo journalctl -u tetra-pulse-addon.service -n 50 --no-pager
# Stop only the add-on:
sudo systemctl disable --now tetra-pulse-addon.service
```

If you no longer want the add-on, after backing up any local config you wish to keep, remove only its unit and its directories, then `sudo systemctl daemon-reload`. Never remove Nexus-BS files. The dedicated service account can be removed separately after ensuring no other service uses it.

## Tested behavior and limitations

- **Field prototype:** Nexus-BS 0.1.80 with Raspberry Pi 4 and SXceiver HAT; user confirmed a direct SDS test arrived on an authorised Motorola terminal and supplied dashboard captures. No latency/coverage benchmark or conformance certification was performed.
- **Standalone release:** offline integration tests with mock Nexus HTTP responses and mock WebSocket. They check parsing, warning deduplication, unverified SDS metadata, static/JSON routes, password rejection, cross-origin rejection, recipient and length restrictions, exact command payload, history and rate limiting. Python, JavaScript and Bash syntax checks passed. No live radio transmissions or hardware tests from the release tests.

```bash
python3 test_release.py
bash -n install.sh
node --check static/app.js  # optional, requires Node
```

Nexus versions newer than 0.1.80, auth-enabled upstream setups, actual RF power or calibrated RSSI, GPS decoding and delivery reporting are not verified. The interface shows unknown/missing data rather than fabricating measurements. Calling direction and TX/RX status are logical interpretations of available telemetry. No guarantee is made about future releases.

## Architecture

```mermaid
flowchart LR
    A[Browser] <-->|HTTP / SSH tunnel| B[TETRA PULSE add-on\nseparate unprivileged service]
    B -->|GET snapshot, site, system, optional radioid| C[Nexus-BS original dashboard :8080]
    B -. optional authenticated SDS request via WS .-> C
    C <--> D[Nexus-BS base station]
    D <--> E[SXceiver and authorised terminals]
    D <--> F[TetraPack / Brew]
```

Protocol reference: [Nexus-BS v0.1.80 dashboard server](https://github.com/invictus737/nexus-bs/blob/v0.1.80/crates/tetra-entities/src/net_dashboard/server.rs) and [state schema](https://github.com/invictus737/nexus-bs/blob/v0.1.80/crates/tetra-entities/src/net_dashboard/state.rs). TETRA PULSE is independent application code, not a distribution of Nexus-BS.

**Technical paper:** [TETRA PULSE technical paper (PDF)](docs/TETRA-PULSE-Technical-Paper.pdf).

## Support / Lizenz

**No support / Kein Support.** Experimental project provided as-is; no promised updates, warranty or liability assurance. No software license has been selected for this repository yet; publication alone does not grant a blanket redistribution license. All third-party product names belong to their respective owners.
