# Deployment Guide

## Supported local deployment

Windows 10/11 with Python 3.11 or 3.12 is the primary supported configuration. Follow the root README, activate `.venv`, set any required OAuth developer credentials in that same PowerShell session, and start `python main.py web`.

The default bind address is `127.0.0.1`, public Gradio sharing is disabled, and the interface has no multi-user authentication. Do not bind it to a LAN or public interface unless an authenticated TLS reverse proxy and host firewall are configured by an experienced operator.

## Docker CPU deployment

Docker is an optional compatibility target for local processing and review:

```powershell
docker compose build
docker compose up -d
docker compose ps
docker compose logs -f video-clipper
```

Open `http://127.0.0.1:7860`. Persistent volumes map `input`, `output`, `.cache`, and `models`. Ollama is expected on the host at `http://host.docker.internal:11434`.

The image runs as an unprivileged user, includes FFmpeg, has an HTTP health check, and binds the published port to host loopback. It is a large image because local transcription and multimodal dependencies include PyTorch and model runtimes.

### Docker limitations

The stock container sets `VIDEO_CLIPPER_SOCIAL_ENABLED=false`. Social OAuth, publishing, and the scheduling worker require a secure OS credential-vault integration. The image deliberately does not fall back to plaintext token files. GPU acceleration is not configured in the supplied Compose file. Browser-based OAuth callback routing also requires deployment-specific configuration.

Do not enable social publishing in a container until all of the following exist:

- a supported secure keyring/secret manager;
- persistent encrypted credential storage;
- exact HTTPS OAuth redirect URIs where required;
- an authenticated TLS reverse proxy;
- restricted ingress and egress;
- protected persistent volumes and backups;
- a documented secret-rotation process;
- monitoring for worker failures and platform quota errors.

## Always-on scheduling

Scheduled publishing runs in the web process. `restart: unless-stopped` helps recover process/container failures, but it is not high availability. Host shutdown, sleep, network loss, expired authorization, or provider downtime can delay or fail jobs. The worker recovers stale `processing` jobs and checks the publication ledger before retrying.

For a dedicated server, use one application replica only. Multiple replicas sharing `schedule.json` are unsupported because JSON-file locking is process-local, not distributed. A future multi-replica deployment would require a transactional database and distributed job queue.

## Health and backup

The container health check requests `/` every 30 seconds after a 60-second startup allowance. It verifies HTTP availability, not model readiness or social credentials.

Back up:

- `output/publications.json`;
- `output/schedule.json`;
- generated clips that cannot be recreated;
- the external secret store through its supported mechanism.

The `.cache` and `models` volumes are reproducible downloads/derivatives and can be rebuilt, though doing so may be slow.

## Upgrade

Stop the service, back up `output`, rebuild, and start it again:

```powershell
docker compose down
docker compose build --pull
docker compose up -d
```

Review release notes and rerun the test suite before using a new version for scheduled publishing.

