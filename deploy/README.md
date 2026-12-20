# Deploying on a Proxmox LXC with Docker and Tailscale

The site runs in Docker inside a Proxmox LXC on the home network. Tailscale gives it a real HTTPS
address, `https://undervolt.<your-tailnet>.ts.net`, reachable from your own devices at home or
away. Nothing is exposed to the internet: there is no port to open on the router, and Funnel stays off.

```
tailnet ──HTTPS──> tailscale (serve :443) ──> caddy :8080 ──> web (gunicorn) ──> db (PostgreSQL)
LAN     ──HTTP───> <lxc-ip>:80 ─────────────> caddy :80   ──┘
```

- **Tailscale** (container `tailscale`) joins your tailnet and serves HTTPS with a certificate
  Tailscale issues and renews. It runs in userspace mode, so it needs no `/dev/net/tun`.
- **Caddy** proxies to gunicorn and serves `media/` itself:
  - it answers Range requests, so videos load, seek and loop;
  - it sends `nosniff` and a `sandbox` CSP, and PDFs as attachments;
  - it tells Django whether a request came in over HTTPS (port 8080, behind `tailscale serve`) or
    plain HTTP (port 80, the LAN), overwriting anything the client sent.
- **The LAN entrance** `http://<lxc-ip>/` shows the public pages to devices without Tailscale.
  The admin path answers 404 there, on purpose: the admin needs HTTPS cookies.

## 1. Tailscale console (once)

In <https://login.tailscale.com/admin/dns>:
1. **MagicDNS**: on. Your devices then resolve `undervolt.<your-tailnet>.ts.net`.
2. **HTTPS Certificates**: enable, at the bottom of the page. This is what lets `tailscale serve`
   get a certificate.

In <https://login.tailscale.com/admin/settings/keys>, **Generate auth key**:
- **not** reusable and **not** ephemeral. The node must stay in the tailnet after a restart.
- It is only used for the first start; the node's identity is then kept in a Docker volume.

After the first start, open the `undervolt` machine in the console and **disable key expiry**.
Otherwise the site leaves the tailnet when the node key expires (180 days by default).

Optional, if you share your tailnet with other people:
- **Why:** in userspace mode Tailscale forwards every port of the `undervolt` node into the stack,
  so a tailnet device can also open `http://undervolt.<tailnet>.ts.net:8080` or `:80` directly.
  That traffic is still encrypted by WireGuard, and Caddy never trusts client-sent forwarding
  headers, so for your own devices this is harmless.
- **How to limit it to HTTPS:** in **Access controls**, allow only `tcp:443` to that machine.
  For example, tag it `tag:undervolt` and grant `{"src": ["autogroup:member"], "dst": ["tag:undervolt"], "ip": ["tcp:443"]}`.

## 2. The LXC in Proxmox

Create a container (**Create CT**) with:

| Setting | Value | Why |
|---|---|---|
| Template | Debian 12 (or 13) | Small, stable, and Docker's official packages support it. |
| Unprivileged container | **yes** (default) | Root inside the LXC is not root on the Proxmox host. If anything in the stack is compromised, it stays boxed in. |
| Features → **nesting** | **on** | Docker creates its own namespaces and cgroups inside the LXC; without nesting, containers fail to start. |
| Features → **keyctl** | **on** | Docker (runc) uses the kernel keyring. In an unprivileged LXC it fails without this, with errors such as `permission denied` on `keyctl`. |
| Cores | 2 | Gunicorn runs 3 workers; imports download and resize media. |
| Memory | 2048 MB, swap 512 MB | PostgreSQL + 3 gunicorn workers + Caddy + Tailscale use about 600–900 MB. The rest is headroom for builds and imports. |
| Disk | 20–32 GB | Docker images (about 2 GB), the database, and the media volume. Each game brings a video and a few images, about 10–40 MB a game. |
| Network | static IP (or a DHCP reservation) | The LAN entrance and `ALLOWED_HOSTS` use this address, so it must not change. |
| Options → **Start at boot** | **yes** | The site comes back after a power cut or a host reboot. Docker restarts the containers itself (`restart: unless-stopped`). |

Not needed:
- **`/dev/net/tun` passthrough or a privileged container:** Tailscale runs in userspace mode.
- **Tailscale installed in the LXC itself:** it runs as a container, so the whole setup lives in the repository.

> If the LXC's disk is on ZFS: Docker's `overlay2` needs ZFS 2.2 or later, which ships with
> Proxmox 8.1+. On older ZFS, Docker falls back to the slow `vfs` driver. Update Proxmox, or put
> the LXC on LVM-thin or ext4 storage.

## 3. Docker in the LXC

In the LXC console, as root:

```bash
apt update && apt install -y ca-certificates curl git
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/debian $(. /etc/os-release && echo "$VERSION_CODENAME") stable" > /etc/apt/sources.list.d/docker.list
apt update && apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
docker run --rm hello-world     # checks nesting and keyctl
```

## 4. The site

```bash
git clone https://github.com/UnderVoltLabs/game-reviews.git /opt/undervolt
cd /opt/undervolt
cp deploy/env.example .env
chmod 600 .env
nano .env        # fill every <...>: see the comments in the file
docker compose -f compose.prod.yaml up -d --build
docker compose -f compose.prod.yaml logs -f tailscale web   # wait for gunicorn's "Booting worker" and tailscale's login
```

Then:
1. **Remove the auth key** from `.env` (`TS_AUTHKEY=`), then run
   `docker compose -f compose.prod.yaml up -d --force-recreate tailscale caddy` so the containers
   drop it too (Caddy follows Tailscale's network namespace). It is no longer
   needed: the node's identity lives in the `tailscale-state` volume.
2. **Check the HTTPS address:** open `https://undervolt.<your-tailnet>.ts.net` from a device on
   Tailscale. The first visit can take a few seconds while the certificate is issued.
3. **Create the admin account and enrol your phone**, in your own terminal (the second command
   prints the 2FA secret):
   ```bash
   docker compose -f compose.prod.yaml exec web python manage.py createsuperuser
   docker compose -f compose.prod.yaml exec web python manage.py setup_admin_2fa <username>
   ```
   Then follow [Admin security](../README.md#admin-security): Microsoft Authenticator, and keep
   the backup codes on paper.
4. **Open the admin** at `https://undervolt.<your-tailnet>.ts.net/<ADMIN_URL>`.
5. **Raise HSTS once HTTPS has worked for a day:** set `SECURE_HSTS_SECONDS=300`, then
   `31536000`, each time followed by `docker compose -f compose.prod.yaml up -d`.

## 5. Updates

```bash
cd /opt/undervolt
git pull
docker compose -f compose.prod.yaml pull                 # postgres, tailscale, caddy security fixes
docker compose -f compose.prod.yaml build --pull         # fresh python base image
docker compose -f compose.prod.yaml up -d                # migrations run on start
```

Do this about once a month even without code changes: the image tags (`postgres:17`,
`tailscale/tailscale:stable`, `caddy:2-alpine`, `python:3.14-slim`) only receive security fixes
when you pull them.

## 6. Backups

Use both: they protect against different things.

- **Proxmox:** Datacenter → Backup → a nightly job for the LXC (`snapshot` mode). It restores the
  whole machine in one click.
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

Restore, with the site stopped so nothing writes meanwhile:

```bash
cd /opt/undervolt
docker compose -f compose.prod.yaml stop web caddy
docker compose -f compose.prod.yaml exec -T db \
  sh -c 'pg_restore --clean --if-exists --no-owner --exit-on-error --single-transaction -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
  < /var/backups/undervolt/db_<date>.dump
docker compose -f compose.prod.yaml run --rm --no-deps -T web tar -xzf - -C /app/media \
  < /var/backups/undervolt/media_<date>.tar.gz
docker compose -f compose.prod.yaml up -d
```

## Troubleshooting

- **The `.ts.net` address does not resolve:** MagicDNS is off in the console, or the device is
  not connected to Tailscale.
- **Certificate error on the first visit:** "HTTPS Certificates" is not enabled in the console.
  Enable it, then recreate the pair (Caddy lives in Tailscale's network namespace and must follow it):
  `docker compose -f compose.prod.yaml up -d --force-recreate tailscale caddy`.
- **400 Bad Request:** the address you used is not in `ALLOWED_HOSTS`, in `.env`.
- **The admin answers 404 on `http://<lxc-ip>/`:** expected. Use the `https://…ts.net` address.
- **Both addresses stop answering after Tailscale restarted on its own:** recreate the pair with
  `docker compose -f compose.prod.yaml up -d --force-recreate tailscale caddy`.
- **Locked out after failed logins:**
  `docker compose -f compose.prod.yaml exec web python manage.py axes_reset`.
