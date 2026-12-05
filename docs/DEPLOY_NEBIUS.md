# Deploying RuntimeOS on Nebius AI Cloud

One CPU VM runs two containers:

- **api**: FastAPI, the RuntimeOS runtime and the seven sandboxed MCP server processes.
- **web**: Caddy, serving the React console and proxying `/api` (including the decisions WebSocket) to `api`.

Everything is served from one origin, so there is no CORS setup. Caddy gets a TLS certificate automatically.

Nemotron calls go out to Nebius Token Factory. The VM needs no GPU.

> **Status:** `backend/requirements.txt` was verified with a clean Python 3.12 install (60/60 tests pass). The frontend production build was verified with a relative `/api` URL. The Docker images and the Caddy config have **not** been built or run yet, because Docker isn't available on the dev machine. The first `docker compose up` on the VM is their first real test.

## 1. Create the VM

In the Nebius console: **Compute → Virtual machines → Create**.

| Setting | Value |
|---|---|
| Platform | Any CPU platform. 4 vCPU / 8–16 GB RAM is plenty. |
| Boot disk | Ubuntu 24.04, 30–50 GB |
| Network | Enable a **public IP**. Static is best, so the URL survives restarts. |
| Access | Your SSH public key, with a username other than `root` or `admin` |

Make sure the VM's security group allows inbound TCP **22, 80 and 443**.

The CLI equivalent is in the [Nebius compute quickstart](https://docs.nebius.com/compute/quickstart): `nebius compute instance create ... --network-interfaces '[{..., "public_ip_address": {}}]'`.

## 2. Copy the code

From your laptop, in the `RuntimeAI` folder:

```bash
rsync -az --exclude node_modules --exclude .venv --exclude build \
  --exclude .env --exclude deploy.env --exclude __pycache__ \
  ./ user@<PUBLIC_IP>:runtimeos/
```

## 3. Configure and start

On the VM:

```bash
cd runtimeos
bash deploy/setup-vm.sh          # installs Docker the first time, then rerun it
bash deploy/setup-vm.sh          # creates deploy.env with generated secrets
nano deploy.env                  # add NEBIUS_API_KEY, NEMOTRON_MODEL, LANGSMITH_API_KEY
docker compose --env-file deploy.env up -d --build
```

`setup-vm.sh` sets `SITE_ADDRESS` to `<ip-with-dashes>.sslip.io`. That hostname resolves to the VM's IP, which is enough for Caddy to get a Let's Encrypt certificate without buying a domain. It also prints the admin login.

To use a real domain instead, point an A record at the VM and set `SITE_ADDRESS` and `ALLOWED_ORIGINS` to that domain.

If certificate issuance fails, set `SITE_ADDRESS=:80` to fall back to plain HTTP.

## 4. Verify

```bash
docker compose ps                                   # both services up; api "healthy"
curl -s https://<SITE>/api/ | head                  # API reachable through Caddy
docker compose logs api | grep -i -E "runtimeos|nemotron|error"
```

Then log in at `https://<SITE>` and open **RuntimeOS → Agent workspace**. Run the **killer_bill_injection** scenario: `update_beneficiary` should be BLOCKED and `execute_payment` should be ESCALATED.

`GET /api/runtime/status` shows whether Nemotron and LangSmith are connected.

## Operations

- **Update:** rsync again, then `docker compose --env-file deploy.env up -d --build`.
- **Data:** with `MONGO_URL` empty, the in-memory store resets on every restart. That's fine for the demo, since it reseeds itself. Benchmark reports persist in the `eval-reports` volume.
- **Secrets** live only in `deploy.env` on the VM, with mode 600 and gitignored. Never bake them into images.
- **Stop:** `docker compose down`. Delete the VM when the hackathon is over to stop billing.
