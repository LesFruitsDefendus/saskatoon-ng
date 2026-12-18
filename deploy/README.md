# Production deployment (Docker)

Pushing to the `prod` branch runs `.github/workflows/deploy.yml`:

1. the test suite (`tests.yml`),
2. builds `Dockerfile.prod` and pushes `ghcr.io/lesfruitsdefendus/saskatoon-ng:<sha>` (and `:prod`),
3. SSHes into the server, which runs `deploy.sh <sha>`.

```
VPS (Docker only)
 ├─ caddy  :80/:443  automatic HTTPS, serves /media/* from a volume, proxies the rest to web
 ├─ web    gunicorn  static files served by WhiteNoise (collected at image build time)
 └─ db     mysql     data volume, never published
volumes: media, logs, mysql_data, caddy_data, caddy_config
```

What happens where:

| Step | Where |
|---|---|
| `pip install`, `compilemessages`, `collectstatic` | image build (CI) |
| `check --deploy`, DB backup, `migrate`, container swap | `deploy.sh` on the server |

Migrations run while the previous container still serves traffic: keep them backward-compatible.

## Files

| File | On the server | Notes |
|---|---|---|
| `compose.yml` | `/srv/saskatoon/compose.yml` | |
| `Caddyfile` | `/srv/saskatoon/Caddyfile` | |
| `deploy.sh`, `backup.sh` | `/srv/saskatoon/` | executable |
| `env.example` | `/srv/saskatoon/.env` | compose variables: `IMAGE_TAG`, `DOMAIN` |
| `mysql.env.example` | `/srv/saskatoon/mysql.env` | `chmod 600` |
| `saskatoon.env.example` | `/srv/saskatoon/saskatoon.env` | `chmod 600`, mounted as `saskatoon/.env` |

Changes to `compose.yml` or `Caddyfile` are copied to the server by hand, then `docker compose up -d`.

## Fresh server setup

1. **Provision** Debian 12 / Ubuntu 24.04, 2 vCPU, 2–4 GB RAM, plus a swap file.
2. **Harden**: sudo admin user with SSH keys; `PasswordAuthentication no` and `PermitRootLogin no`;
   `unattended-upgrades`; `ufw allow OpenSSH`, `80/tcp`, `443/tcp`, `443/udp`.
   Ports published by Docker bypass ufw: only `caddy` may have a `ports:` section.
3. **Docker**: install Docker Engine + compose plugin from Docker's apt repository.
   Set `{"log-driver": "local"}` in `/etc/docker/daemon.json` so container logs rotate.
4. **Deploy user**: `adduser --disabled-password deploy && usermod -aG docker deploy`.
   The docker group is root-equivalent, so restrict the CI key to the deploy script in
   `~deploy/.ssh/authorized_keys`:
   ```
   command="/srv/saskatoon/deploy.sh",restrict ssh-ed25519 AAAA... github-deploy
   ```
5. **Files**: create `/srv/saskatoon` (owned by `deploy`) with the files above.
6. **Backups**: cron `15 3 * * * /srv/saskatoon/backup.sh nightly`, and copy `backups/` plus the
   media volume (`/var/lib/docker/volumes/saskatoon_media/_data`) off the server (restic, rclone, ...).

## GitHub setup

- Environment `production`, restricted to the `prod` branch, with secrets:
  `DEPLOY_HOST`, `DEPLOY_SSH_KEY` (private key of the CI key above), `DEPLOY_KNOWN_HOSTS`
  (`ssh-keyscan <host>`, checked by hand once).
- After the first image push, make the GHCR package public (the repository is public), or
  `docker login ghcr.io` on the server with a token that has `read:packages`.
- Branch protection on `prod`.

## Migrating from the old server

Restore the data **before** the first deploy, otherwise `migrate` creates an empty schema first.
Rehearse with a temporary subdomain (`DOMAIN` and `SASKATOON_DOMAIN_NAME`) pointing at the new server.

```sh
# old server
mysqldump --single-transaction --default-character-set=utf8mb4 saskatoon | gzip > saskatoon.sql.gz
tar czf media.tgz -C /path/to/saskatoon/media .

# new server, in /srv/saskatoon
docker compose up -d db
gunzip -c saskatoon.sql.gz | docker compose exec -T db sh -c 'exec mysql -uroot -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE"'
docker compose pull web
docker compose run --rm --no-deps -v "$PWD":/import web tar xzf /import/media.tgz -C /app/saskatoon/media
docker compose up -d caddy
./deploy.sh <full sha of the prod branch>
```

Cutover: put the old site in maintenance, repeat the dump/restore with fresh data, switch `DOMAIN`
and `SASKATOON_DOMAIN_NAME` to the real domain, `docker compose up -d`, then switch DNS.

## Operations

| Task | Command (in `/srv/saskatoon`) |
|---|---|
| Logs | `docker compose logs -f web`, `docker compose exec web tail -f saskatoon/logs/saskatoon.log` |
| Django shell | `docker compose exec web python saskatoon/manage.py shell` |
| Create superuser | `docker compose exec web python saskatoon/manage.py createsuperuser` |
| Roll back | `./deploy.sh <previous sha>` (see `deploys.log`). Migrations are not reversed: restore the `pre-<sha>` dump if needed |
| Restore a dump | `gunzip -c backups/X.sql.gz \| docker compose exec -T db sh -c 'exec mysql -uroot -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE"'` |
| Update Caddy / MySQL patch versions | `docker compose pull caddy db && docker compose up -d` |

## Local test of the production image

```sh
make requirements   # regenerate requirements/prod.txt after changing setup.py
make prod-image     # builds saskatoon:prod
```
