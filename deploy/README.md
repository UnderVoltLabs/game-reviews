# Deploying on a Proxmox LXC with Docker and Tailscale

The full procedure, from an empty Proxmox to the site online with your existing reviews:

1. [Tailscale console](#1-tailscale-console)
2. [Download the Debian template](#2-download-the-debian-template)
3. [Create the LXC](#3-create-the-lxc)
4. [Install Docker in the LXC](#4-install-docker-in-the-lxc)
5. [Get the code and write the production `.env`](#5-get-the-code-and-write-the-production-env)
6. [First start](#6-first-start)
7. [Move your data from the development machine](#7-move-your-data-from-the-development-machine)
8. [Admin, 2FA and final checks](#8-admin-2fa-and-final-checks)
9. [Backups](#9-backups)
10. [Updates](#10-updates)

The site runs in Docker inside an unprivileged Proxmox LXC on the home network. Tailscale gives
it a real HTTPS address, `https://undervolt.<your-tailnet>.ts.net`, reachable from your own
devices at home or away. Nothing is exposed to the internet: there is no port to open on the
router, and Funnel stays off.

```
tailnet ──HTTPS──> tailscale (serve :443) ──> caddy :8080 ──> web (gunicorn) ──> db (PostgreSQL)
LAN     ──HTTP───> <lxc-ip>:80 ─────────────> caddy :80   ──┘
```

- **Tailscale** (container `tailscale`) joins your tailnet and serves HTTPS with a certificate
  Tailscale issues and renews. It runs in userspace mode, so it needs no `/dev/net/tun`.
- **Caddy** proxies to gunicorn and serves `media/` itself:
  - Range requests, so videos load, seek and loop;
  - `nosniff`, a `sandbox` CSP, and PDFs as attachments;
  - it tells Django whether a request came in over HTTPS (port 8080, behind `tailscale serve`) or
    plain HTTP (port 80, the LAN), overwriting anything the client sent.
- **The LAN entrance** `http://<lxc-ip>/` shows the public pages to devices without Tailscale.
  The admin path answers 404 there, on purpose: the admin needs HTTPS cookies.

Values used below; replace them with yours:

| Placeholder | Example | What it is |
|---|---|---|
| `<ctid>` | `120` | The LXC's ID in Proxmox (any free number). |
| `<lxc-ip>` | `192.168.1.50` | A free, fixed address on your LAN, outside the router's DHCP range. |
| `<gateway>` | `192.168.1.1` | Your router. |
| `<proxmox>` | `pve` | Your Proxmox host's name or IP, as you reach it over SSH. |
| `<your-tailnet>` | `tail1234` | Shown in the Tailscale console, DNS tab (`tail1234.ts.net`). |

## 1. Tailscale console

In <https://login.tailscale.com/admin/dns>:
1. **MagicDNS**: on. Your devices then resolve `undervolt.<your-tailnet>.ts.net`.
2. **HTTPS Certificates**: enable, at the bottom of the page. This is what lets `tailscale serve`
   get a certificate.

In <https://login.tailscale.com/admin/settings/keys>, **Generate auth key**:
- **not** reusable and **not** ephemeral, because the node must stay in the tailnet after a restart.
- Copy it (`tskey-auth-…`). It is used once, at the first start, and then removed.

Optional, if you share your tailnet with other people:
- **Why:** in userspace mode Tailscale forwards every port of the `undervolt` node into the stack,
  so a tailnet device can also open `http://undervolt.<your-tailnet>.ts.net:8080` or `:80` directly.
  That traffic is still encrypted by WireGuard, and Caddy never trusts client-sent forwarding
  headers, so for your own devices this is harmless.
- **How to limit it to HTTPS:** in **Access controls**, allow only `tcp:443` to that machine.
  For example, tag it `tag:undervolt` and grant
  `{"src": ["autogroup:member"], "dst": ["tag:undervolt"], "ip": ["tcp:443"]}`.

## 2. Download the Debian template

**In the web UI:** select your storage that holds templates (usually `local`) → **CT Templates** →
**Templates** → search `debian-12-standard` → **Download**.

**Or in a shell on the Proxmox host** (Datacenter → your node → **Shell**, or `ssh root@<proxmox>`):

```bash
pveam update
pveam available --section system | grep debian-12-standard
pveam download local debian-12-standard_12.12-1_amd64.tar.zst   # the exact name the line above shows
pveam list local                                                 # confirms the file name
```

Debian 12 is small, stable, and supported by Docker's official packages. Debian 13 works the
same way if your Proxmox offers it.

## 3. Create the LXC

### In the web UI (Create CT, top right)

| Tab | Field | Value | Why |
|---|---|---|---|
| General | CT ID | `<ctid>` | Any free number. |
| | Hostname | `undervolt` | The name the LXC has on your LAN. The tailnet name comes from `TS_HOSTNAME` in `.env`. |
| | Unprivileged container | **checked** (default) | Root inside the LXC is not root on the Proxmox host. If anything in the stack is compromised, it stays boxed in. |
| | Nesting | **checked** | Docker creates its own namespaces and cgroups inside the LXC; without nesting, containers do not start. |
| | Password / SSH key | your choice | Logging in to the LXC console as root. |
| Template | Template | `debian-12-standard_…` | The one from step 2. |
| Disks | Disk size | **24** GB | Docker images (about 2 GB), the database, and media: 10–40 MB a game (video and images). Easy to grow later, impossible to shrink. |
| CPU | Cores | **2** | Gunicorn runs 3 workers; imports download and process media. |
| Memory | Memory / Swap | **2048** / **512** MB | The stack uses about 600–900 MB; the rest is headroom for builds and imports. |
| Network | Bridge | `vmbr0` | Your LAN bridge. |
| | IPv4 | **Static**: `<lxc-ip>/24`, gateway `<gateway>` | The LAN entrance and `ALLOWED_HOSTS` use this address, so it must not change. A DHCP reservation on the router works too. |
| DNS | | use host settings | Nothing special: MagicDNS is handled inside the Tailscale container. |
| Confirm | Start after created | **unchecked** | One more feature to turn on first. |

Then, on the new container:
1. **Options → Features → Edit → check `keyctl`**. Why: Docker (runc) uses the kernel keyring. In
   an unprivileged LXC, containers fail to start without it, with `permission denied` errors on `keyctl`.
2. **Options → Start at boot → Yes**. Why: the site comes back after a power cut or a host reboot.
   Docker restarts its containers itself (`restart: unless-stopped`).
3. **Start** the container.

### Or in a shell on the Proxmox host (same result)

```bash
pct create <ctid> local:vztmpl/debian-12-standard_12.12-1_amd64.tar.zst \
  --hostname undervolt \
  --unprivileged 1 \
  --features nesting=1,keyctl=1 \
  --cores 2 --memory 2048 --swap 512 \
  --rootfs local-lvm:24 \
  --net0 name=eth0,bridge=vmbr0,ip=<lxc-ip>/24,gw=<gateway> \
  --onboot 1
pct start <ctid>
pct enter <ctid>          # a root shell inside the LXC
passwd                    # set root's password for the web console
```

Use the template name `pveam list local` showed, and your storage if it is not `local-lvm`.

Not needed:
- **`/dev/net/tun` passthrough or a privileged container:** Tailscale runs in userspace mode.
- **Tailscale installed in the LXC itself:** it runs as a container, so the whole setup lives in the repository.

> If the LXC's disk is on ZFS, Docker's `overlay2` needs ZFS 2.2 or later, which ships with
> Proxmox 8.1+. On older ZFS, Docker falls back to the slow `vfs` driver. Update Proxmox, or put
> the LXC on LVM-thin or ext4 storage.

## 4. Install Docker in the LXC

In the LXC (`pct enter <ctid>` on the host, or the container's **Console**), as root:

```bash
apt update && apt full-upgrade -y
apt install -y ca-certificates curl git
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/debian $(. /etc/os-release && echo "$VERSION_CODENAME") stable" > /etc/apt/sources.list.d/docker.list
apt update && apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
docker run --rm hello-world     # checks nesting and keyctl
```

If `hello-world` fails with a permission or keyring error, `nesting` or `keyctl` is off: go back
to step 3.

## 5. Get the code and write the production `.env`

```bash
git clone https://github.com/UnderVoltLabs/game-reviews.git /opt/undervolt
cd /opt/undervolt
cp deploy/env.example .env
chmod 600 .env
nano .env
```

Fill every `<...>`. **Do not copy your development `.env`**: production needs its own secrets. Key
by key:

| Key | Value in production | From your dev `.env`? |
|---|---|---|
| `SECRET_KEY` | a **new** long random key (the command is in the file) | **no**: a new one |
| `DEBUG` | `0` | no |
| `ALLOWED_HOSTS` | `undervolt.<your-tailnet>.ts.net,<lxc-ip>` | no |
| `CSRF_TRUSTED_ORIGINS` | `https://undervolt.<your-tailnet>.ts.net` | no |
| `POSTGRES_USER` / `POSTGRES_DB` | `undervolt` / `undervolt` | same |
| `POSTGRES_PASSWORD` | a **new** long random password | **no**: a new one |
| `TS_AUTHKEY` | the key from step 1 | — |
| `TS_HOSTNAME` | `undervolt` | — |
| `ADMIN_URL` | a **new** secret path, e.g. `<12 random hex>-console/` | **no**: pick a different one |
| `SCREENSCRAPER_*` | your ScreenScraper credentials | **yes**: copy these over |
| `SECURE_HSTS_SECONDS` | `0` for now (raised in step 8) | — |

`DATABASE_URL` is not in this file: `compose.prod.yaml` builds it from the `POSTGRES_*` values. The
proxy keys (`SECURE_PROXY_SSL_HEADER`, `CLIENT_IP_HEADER`…) are set by `compose.prod.yaml` too.

## 6. First start

```bash
cd /opt/undervolt
docker compose -f compose.prod.yaml up -d --build
docker compose -f compose.prod.yaml logs -f tailscale web   # Ctrl+C once gunicorn shows "Booting worker"
```

The first build takes a few minutes. Then:

1. **Check that the node joined the tailnet:** the `undervolt` machine shows up in the Tailscale console.
2. **Disable key expiry** on that machine (⋯ menu → **Disable key expiry**). Otherwise the site
   leaves the tailnet when the node key expires (180 days by default).
3. **Remove the auth key** from `.env` (`TS_AUTHKEY=`), then run
   `docker compose -f compose.prod.yaml up -d --force-recreate tailscale caddy` so the containers
   drop it too. Caddy follows Tailscale's network namespace. The node's identity is kept in the
   `tailscale-state` volume.
4. **Open `https://undervolt.<your-tailnet>.ts.net`** from a device on Tailscale. The site is
   empty for now. The first visit can take a few seconds while the certificate is issued.

## 7. Move your data from the development machine

Your reviews, games, genres, admin account (with its 2FA device) and media all move. The site
runs the same migrations on both sides, so the data fits as is.

### 7.1 Export on the development machine (WSL, in the project folder)

With the dev stack running (`docker compose up -d`):

```bash
cd ~/projects/game-reviews
git pull
COMPOSE_FILE=compose.yaml BACKUP_DIR=./export sh deploy/backup.sh
ls -lh export/      # db_<date>.dump and media_<date>.tar.gz
```

`export/` is ignored by git. Its files hold your password hash and 2FA secret: never commit them.

### 7.2 Copy the two files into the LXC

Through the Proxmox host. It needs no SSH server in the LXC:

```bash
# on the dev machine
scp export/db_*.dump export/media_*.tar.gz root@<proxmox>:/root/
# on the Proxmox host
pct push <ctid> /root/db_<date>.dump /root/db.dump --perms 0600
pct push <ctid> /root/media_<date>.tar.gz /root/media.tar.gz --perms 0600
rm /root/db_*.dump /root/media_*.tar.gz
```

### 7.3 Restore in the LXC

The site is stopped while the data goes in, so nothing writes meanwhile:

```bash
cd /opt/undervolt
docker compose -f compose.prod.yaml stop web caddy
docker compose -f compose.prod.yaml exec -T db \
  sh -c 'pg_restore --clean --if-exists --no-owner --exit-on-error --single-transaction -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
  < /root/db.dump
docker compose -f compose.prod.yaml run --rm --no-deps -T web tar -xzf - -C /app/media < /root/media.tar.gz
docker compose -f compose.prod.yaml up -d
rm /root/db.dump /root/media.tar.gz
```

What each option does:
- `--single-transaction` and `--exit-on-error`: an error changes nothing.
- `--clean --if-exists`: replaces the empty tables the first start created.

Reload `https://undervolt.<your-tailnet>.ts.net`: your reviews, covers and videos are there.

On the dev machine, delete `export/` once the site is checked.

## 8. Admin, 2FA and final checks

Your account came over with the data, including its 2FA device: the **Undervolt Review** entry
already in Microsoft Authenticator works in production too. To start from a fresh secret instead
(recommended if the dev terminal output was shared anywhere), run this in your own terminal:

```bash
docker compose -f compose.prod.yaml exec web python manage.py setup_admin_2fa <username> --reset
```

Then scan the new QR code, delete the old entry in the app, and keep the new backup codes on paper.
Your password came over too. If it was a quick development password, or one you use anywhere else,
change it: `docker compose -f compose.prod.yaml exec web python manage.py changepassword <username>`.
Starting without migrated data? Run `createsuperuser` first, then the same command without `--reset`.

1. **Open the admin** at `https://undervolt.<your-tailnet>.ts.net/<ADMIN_URL>` and log in with your
   username, password and code.
2. **Check the LAN entrance** from a device on your Wi-Fi: `http://<lxc-ip>/` shows the site, and
   `http://<lxc-ip>/<ADMIN_URL>` answers 404.
3. **Raise HSTS** once HTTPS has worked for a day: set `SECURE_HSTS_SECONDS=300`, then
   `31536000`, each time followed by `docker compose -f compose.prod.yaml up -d`.

## 9. Backups

Use both: they protect against different things.

- **Proxmox:** Datacenter → **Backup** → **Add**, a nightly job for `<ctid>` (`snapshot` mode). It
  restores the whole machine in one click.
- **`deploy/backup.sh`:** a consistent database dump plus an archive of `media/`, kept 14 days in
  `/var/backups/undervolt`. A snapshot taken while PostgreSQL writes can be inconsistent; a dump
  is not. The script fails loudly, with no empty file, if either step fails. In the LXC's crontab
  (`crontab -e`):
  ```
  30 3 * * * cd /opt/undervolt && sh deploy/backup.sh >> /var/log/undervolt-backup.log 2>&1
  ```
  Copy `/var/backups/undervolt` off the machine from time to time: a NAS, or another disk.
  The dumps hold password hashes and the 2FA secrets, so encrypt the copies first, for example
  with `age` or `gpg`, and keep the destination private.

Restoring a backup is step 7.3 with the files from `/var/backups/undervolt`.

## 10. Updates

```bash
cd /opt/undervolt
git pull
docker compose -f compose.prod.yaml pull                 # postgres, tailscale, caddy security fixes
docker compose -f compose.prod.yaml build --pull         # fresh python base image
docker compose -f compose.prod.yaml up -d                # migrations run on start
```

Do this about once a month even without code changes: the image tags (`postgres:17`,
`tailscale/tailscale:stable`, `caddy:2-alpine`, `python:3.14-slim`) only receive security fixes
when you pull them. Also run `apt update && apt full-upgrade -y` in the LXC.

## Troubleshooting

- **The `.ts.net` address does not resolve:** MagicDNS is off in the console, or the device is
  not connected to Tailscale.
- **Certificate error on the first visit:** "HTTPS Certificates" is not enabled in the console.
  Enable it, then recreate the pair (Caddy lives in Tailscale's network namespace and must follow
  it): `docker compose -f compose.prod.yaml up -d --force-recreate tailscale caddy`.
- **Both addresses stop answering after Tailscale restarted on its own:** recreate the pair with
  the same command.
- **400 Bad Request:** the address you used is not in `ALLOWED_HOSTS` in `.env`.
- **The admin answers 404 on `http://<lxc-ip>/`:** expected. Use the `https://…ts.net` address.
- **`pg_restore` reports a version error:** both sides run `postgres:17`; run
  `docker compose pull` on the older side.
- **Locked out after failed logins:**
  `docker compose -f compose.prod.yaml exec web python manage.py axes_reset`.
