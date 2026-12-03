# Run on Railway

Skopax runs on [Railway](https://docs.railway.com) as two services in one project: a MongoDB and the Skopax image. This page takes you from an empty project to a first admin, and ends with the settings a maintainer needs to publish the same setup as a Railway template. Railway is a third-party host; the rest of the docs apply unchanged, and nothing here changes the image. To use MongoDB Atlas instead of the Railway MongoDB, see [Run Skopax on MongoDB Atlas](atlas.md).

## Deploy it

1. **Make a project.** In the Railway dashboard, create an empty project.
2. **Add MongoDB.** Add the MongoDB database service to the project and leave its name as `MongoDB`; the references below use that name. It keeps its data on a volume of its own and is reachable inside the project only, over Railway's private network. Do not turn on Public Access for it unless you need it (see [Backups](#backups)).
3. **Add Skopax.** Add a service from a Docker image and give it `ghcr.io/skopax/skopax:0.8.10`. Pin an exact tag as shown, not `latest`: a tag you chose moves only when you move it, so a redeploy or a restart never upgrades Skopax behind your back (see [Upgrades](operations.md#upgrades)). Name the service `skopax`.
4. **Make the secret key once.** On your own machine, run `openssl rand -hex 32` and copy the value into a password manager before you use it. It is the only value you generate by hand.
5. **Set the variables** on the `skopax` service, under Variables:

   | Variable | Value |
   | --- | --- |
   | `MONGO_URI` | `${{MongoDB.MONGO_URL}}` |
   | `SKOPAX_SECRET_KEY` | the value from step 4 |
   | `SKOPAX_BASE_URL` | `https://${{RAILWAY_PUBLIC_DOMAIN}}` |

   `${{MongoDB.MONGO_URL}}` is a reference variable: Railway fills it in with the private connection string of the database, so the password never goes into your own notes. Skopax uses the database name `skopax` when the address names none, which is the case here. `${{RAILWAY_PUBLIC_DOMAIN}}` is the public domain of the service, so generate the domain (step 7) before the first start, or redeploy after you do. Cookies are marked Secure because the base URL starts with `https://` (see [Settings](configuration.md#settings)).

   Keep that key, for example in your password manager, and give the same value on every start. With another key, Skopax cannot open the integration secrets sealed with the old one, so each has to be entered again, and everyone has to sign in again. Railway keeps the variable for you, but keep your own copy too: it is also what you need after a restore.
6. **Set the service settings.** In Settings of the `skopax` service:
   - Healthcheck path: `/actuator/health/liveness`. It answers 200 while the process runs, which is the check the image itself uses. Skopax does not filter by host name, so Railway's own health check host needs no change. The path `/actuator/health` also pings MongoDB, but it answers 503 while the database is down, and a failing health check stops a deploy.
   - Replicas: one replica. That is the supported shape of one Skopax per database. More replicas of the same service are safe, because pods of one Skopax share their database (see [From source, with Docker Compose](../README.md#from-source-with-docker-compose)); they need the same image tag, the same `SKOPAX_SECRET_KEY` and the same `MONGO_URI`. Never point two separate Skopax services at one database.
7. **Add a public domain.** In Settings > Networking of the `skopax` service, choose Generate Domain, with the target port `8080`. The image always listens on `8080` and ignores the `PORT` variable, so the target port must be set to `8080` by hand if Railway does not pick it up; a custom domain works the same way.
8. **Deploy, visit, then trust the proxy.** Deploy, open the public domain once, then set the proxy trust as described in the next section and redeploy. Until it is set, the safe default applies and all visitors share one login limit.

## Behind Railway's proxy

Railway's edge terminates TLS and forwards the request to the service. The image already starts uvicorn with `--proxy-headers`, which reads `X-Forwarded-For` and `X-Forwarded-Proto`, but it only believes them from a trusted peer, and by default that is the local machine only. Without a setting, every visitor looks like one address, so 20 wrong passwords from anyone pause password login for everyone for 15 minutes. This is a safe default, and it is why the setting is needed.

Railway does not publish the address the edge reaches your service from, so read it from Skopax instead:

1. Deploy and open the public domain once.
2. In the Deployments logs of the `skopax` service, find the warning "Forwarded client addresses (X-Forwarded-For) sent by ADDRESS are being ignored". Admins see the same warning in the notices strip after sign-in.
3. Set `FORWARDED_ALLOW_IPS` on the `skopax` service to the address from the warning and redeploy. Prefer listing the individual addresses you saw, separated by commas. Use a range only if it cannot contain a private address of any other service in the project, and take addresses only from a warning logged after a request that came through the public domain. Do not use `*`: it trusts any peer, so any other service in the project could claim to be any client.

The warning stops, and the login limits then count each client on its own. Read [Behind a proxy or ingress](operations.md#behind-a-proxy-or-ingress) for the rest. Skopax needs the original `Host` header to arrive unchanged; check this in the deploy check at the end of this page.

## First run

Open the public domain. A new install sends every page to `/setup`. Read the setup code from the Deployments logs of the `skopax` service: look for `Skopax setup: open ... and enter the code XXXX-XXXX`, then enter the code, an email, a name and a password (12 to 256 characters) to create the first admin. See [First run](../README.md#first-run). To skip the form, set `SKOPAX_ADMIN_EMAIL` and `SKOPAX_ADMIN_PASSWORD` on the service before the first start. If you lose the code, see [Lost setup code](operations.md#lost-setup-code).

## Upgrades

1. Back up the database (see below).
2. Read the upgrade note of the new release under Upgrading to in [Settings](configuration.md#settings) and in the changelog.
3. Change the image tag of the `skopax` service to the new exact version and deploy. Keep the same `SKOPAX_SECRET_KEY`. Railway starts the new deployment and, once its health check passes, stops the old one, so two versions can run side by side for a short time; releases whose note says to upgrade every pod at once need the service stopped first.
4. Migrations run at start (see [Upgrades](operations.md#upgrades)). There is no downgrade path: going back means restoring the backup.

## Backups

What to keep:

- **The database.** Everything Skopax stores is in the MongoDB volume. Use Railway's backups for the volume, and take a `mongodump` archive before every upgrade: with Public Access turned on for a moment, run `mongodump --uri "$URL" --db skopax --archive > skopax-backup.archive` from your own machine, with `URL` set to the public connection string shown on the MongoDB service, then turn Public Access off again. Restore with `mongorestore --archive`.
- **The secret key.** Keep `SKOPAX_SECRET_KEY` outside Railway as well. A database backup restored without the key you used cannot open the integration secrets sealed in it.

A fork of this repository that deploys from its Dockerfile instead of the image must set the healthcheck path `/actuator/health/liveness` in the Railway settings by hand; the repository holds no Railway config file.

## Costs

Railway bills the project for what the services use, so a Skopax service and a MongoDB with a volume add to your Railway usage; see Railway's pricing page for the current terms.

## Publish as a template

For maintainers. This part needs a Railway account and is done in the dashboard; nothing in this repository talks to Railway. Start from a project made with the steps above, then open the project Settings, choose Create Template under Generate Template from Project, and check the composer against this list.

Services:

| Service | Source | Settings |
| --- | --- | --- |
| `MongoDB` | Railway's MongoDB database service | its own volume, no public networking |
| `skopax` | Docker image `ghcr.io/skopax/skopax:0.8.10`, an exact tag, never `latest` | healthcheck path `/actuator/health/liveness`, one replica, public networking on with target port `8080`, no start command |

Variables on `skopax`:

| Variable | How it is set |
| --- | --- |
| `MONGO_URI` | reference: `${{MongoDB.MONGO_URL}}` |
| `SKOPAX_BASE_URL` | reference: `https://${{RAILWAY_PUBLIC_DOMAIN}}` |
| `SKOPAX_SECRET_KEY` | generated at deploy: `${{secret(64, "0123456789abcdef")}}`; the deployer must copy it to a safe place, as the description says |
| `FORWARDED_ALLOW_IPS` | not defined in the template; the deployer sets it after the first start, as in [Behind Railway's proxy](#behind-railways-proxy) |
| `SKOPAX_ADMIN_EMAIL`, `SKOPAX_ADMIN_PASSWORD` | not in the template; the setup page makes the first admin |

Give `SKOPAX_SECRET_KEY` a description that says to copy the value and keep it, with the consequence of losing it from above. A generated value is shown in the variables of the deployed service. Update the image tag of the template at every release, and publish it only after it has been deployed once from the template and the steps above worked. In that deploy, also check that the public domain reaches Skopax with its original `Host` header, that only the proxy's addresses appear in the forwarded-address warning, and that the MongoDB service is reachable from `skopax` over the private network only.
