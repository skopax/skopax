# Run Skopax on MongoDB Atlas

Skopax keeps everything in one MongoDB database, named by `MONGO_URI`. [MongoDB Atlas](https://www.mongodb.com/docs/atlas/) is MongoDB's hosted service, and Skopax runs on it with nothing but a `mongodb+srv://` address: no code, image or setting changes. Atlas is a third-party service; the rest of the docs apply unchanged. This page takes you from an empty Atlas project to a Skopax that reads and writes its own database there.

## Which tier

Skopax uses ordinary MongoDB features only: plain and TTL indexes, unique indexes, `find`, `findAndModify`, regular expression matches and a few aggregation pipelines of `$match`, `$project`, `$sort`, `$unwind` and `$group`. It uses no transactions, change streams, text, search or vector search indexes, and no server-side JavaScript, so every Atlas tier below runs it. The tiers differ in size, speed and safety:

| Tier | Use it for | Limits that matter (as published on Atlas's [Free](https://www.mongodb.com/docs/atlas/reference/free-shared-limitations/) and [Flex](https://www.mongodb.com/docs/atlas/reference/flex-limitations/) pages) |
| --- | --- | --- |
| Free (M0) | Trying Skopax out | Small storage, a low operations-per-second cap, a connection cap, a weekly data-transfer cap, no private endpoints or peering, no dependable backups, and Atlas pauses an idle free cluster. |
| Flex | A small trial or a small team | More storage and throughput than Free, a daily snapshot, no private endpoints or peering, no point-in-time restore. |
| M10 or larger (dedicated) | Production | Storage and memory you choose, auto-scaling storage, Atlas backups with point-in-time restore, private endpoints and VPC peering, and the full set of metrics and alerts. |

Run production on M10 or larger. Skopax reads and writes all the time (the board, the activity feed, the investigator and the search by meaning indexer), so a cluster that throttles operations makes the board slow, and a free cluster that fills up stops taking writes. Search by meaning alone adds about 1 KB per vector (see [Search by meaning](operations.md#search-by-meaning)). A free cluster is also not a place for data you cannot lose: it has no backup you can rely on. The limits are those published on Atlas's pages linked in the table heading; check them before you size.

## Create the cluster and a user

1. **Make the cluster.** In the Atlas dashboard, create a project and a cluster of the tier above. Pick a region close to where Skopax runs.
2. **Make a database user.** Under Database Access, add a database user with password authentication. Under Database User Privileges, choose Specific Privileges and add the built-in role `readWrite` on the database `skopax`. Do not use `atlasAdmin`, and do not use "Read and write to any database": a leaked Skopax password should open the `skopax` database and nothing else. Skopax needs no other privilege; it makes its own collections and indexes in `skopax` at start.
3. **Keep the password.** Let Atlas generate it, copy it into your password manager, and use a user of its own for Skopax only.

If you keep the database name `skopax` (the default), nothing else is needed. A different name works too: put it in the address path (below) and in the role.

## Let Skopax reach the cluster

Atlas drops every connection from an address that is not on the project's IP access list. Under Network Access, add the address your Skopax connects from:

- **Docker on a host:** the public egress address of that host.
- **Kubernetes:** the egress addresses of the nodes, or of the NAT gateway they leave through.
- **Railway:** the static outbound IPs of the project, if your Railway plan has them (see Railway's current docs for which plans have them). Railway has no private path into Atlas. If you have no fixed outbound address, run Skopax on a host that has one, or use Railway's own MongoDB (see [Run on Railway](railway.md)).

Never add `0.0.0.0/0` ("allow access from anywhere"). It opens the cluster to the whole internet, so the only things between the world and your data are one database password and the cluster's TLS; a leaked password, or a password guessed against it, is then enough. List the addresses you use, and nothing wider.

On M10 or larger, prefer a private path: a private endpoint (AWS PrivateLink, Azure Private Link or Google Cloud Private Service Connect) or VPC peering with the network Skopax runs in. The cluster then needs no public access list entry for Skopax at all. Free and Flex clusters support neither.

## Get the address

1. In the dashboard, open Connect on the cluster and choose Drivers. Copy the address that starts with `mongodb+srv://`. It looks like `mongodb+srv://skopax:<password>@cluster0.abcde.mongodb.net/?retryWrites=true&w=majority`.
2. Replace `<password>` with the percent-encoded password of the user (see below), and put the database name in the path, before the `?`:

       mongodb+srv://skopax:<password>@cluster0.abcde.mongodb.net/skopax?retryWrites=true&w=majority

   Without a name in the path Skopax uses `skopax` anyway (or the value of `MONGO_DB`), but write it, so the address says which database it means.
3. **Encode special characters in the password.** The password sits inside a URL, so each of `: / ? # [ ] @ % + &` and a space must be written as a percent code (`@` as `%40`, `/` as `%2F`, `:` as `%3A`, `%` as `%25`). An unencoded `@` or `/` makes the address wrong: the password is cut short, or the host is misread. The simplest way is a password of letters and digits only. Otherwise let a tool do it, and read the password from the prompt rather than the command line:

       python3 -c 'import getpass, urllib.parse; print(urllib.parse.quote(getpass.getpass(), safe=""))'

The address holds the password, so treat it as a secret from the moment you paste it: never in a ConfigMap, a values file you commit, a compose file you commit, a settings file or a chat message.

## Put the address where Skopax reads it

- **Docker.** Give it as `MONGO_URI` in the environment of the container, from a file or a secret store that is not in git, for example `docker run --env-file ./skopax.env ...` with `MONGO_URI=...` as a line of that file. See [the quickstart](../README.md#quickstart) for the rest of the command, and leave out the local MongoDB container. With Docker Compose, remove the `mongo` service and the `depends_on` that points at it.
- **Kubernetes.** Put it in the Secret the chart reads, under the key `mongo-uri` (or the key named by `secrets.mongoUriKey`), next to `secret-key`:

      read -rs MONGO_URI && export MONGO_URI
      kubectl --namespace skopax create secret generic skopax \
        --from-literal=secret-key="$(openssl rand -hex 32)" \
        --from-file=mongo-uri=/dev/stdin <<<"$MONGO_URI"

  `read -rs` takes the address from the prompt without showing it, so it stays out of the shell history; paste the full `mongodb+srv://...` address there. Do not write the address with its password on a command line: it lands in the shell history and, while the command runs, in the process list.

  Then set `secrets.existingSecret: skopax`, as in [the chart README](../charts/skopax/README.md). Never put it in the `env` value or in a ConfigMap: the chart's `env` cannot hold `MONGO_URI`, and a ConfigMap is not secret. Skip [MongoDB in the same cluster](../charts/skopax/README.md#mongodb-in-the-same-cluster).
- **Railway.** Set the variable `MONGO_URI` on the `skopax` service to the address, instead of `${{MongoDB.MONGO_URL}}`, and do not add the MongoDB service. See [Run on Railway](railway.md).

The `mongodump` and `mongorestore` commands below take the address as `--uri "$MONGO_URI"`, so set `MONGO_URI` the same way with `read -rs` first; other users of the machine can see the arguments of a running command, so run them on a machine only you use.

Keep the same `SKOPAX_SECRET_KEY` as ever; moving to Atlas does not change it. To bring over an existing install, restore a `mongodump` archive of the old database with `mongorestore --uri "$MONGO_URI" --nsInclude 'skopax.*' --archive` while Skopax is stopped, then start it against Atlas with the same key. If the database on Atlas has another name than the old one, add `--nsFrom 'skopax.*' --nsTo 'NEWNAME.*'` and give that name in the address and the role.

## TLS

Atlas requires TLS, and the `mongodb+srv://` scheme turns it on by default, so there is nothing to set in Skopax. The driver checks the cluster's certificate against the system's certificate authorities. Do not add `tlsAllowInvalidCertificates` or `tlsInsecure` to the address to make an error go away: they switch the check off and let anyone on the path pose as your database.

## Backups

- **M10 or larger:** turn on Atlas backups for the cluster (Backup in the dashboard), and add continuous cloud backup for point-in-time restore if you need it. Take a snapshot before every upgrade (see [Upgrades](operations.md#upgrades)).
- **Free:** there is no backup you can rely on. Take a `mongodump` of the `skopax` database before every upgrade and keep it: `mongodump --uri "$MONGO_URI" --db skopax --archive > skopax-backup.archive`. Flex keeps one snapshot a day; take your own dump before an upgrade there too.
- **The secret key.** Keep `SKOPAX_SECRET_KEY` outside Atlas as well. A restored database cannot open the integration secrets sealed in it without the key you used.

## Check that it works

Start Skopax and look at three things:

1. `GET /actuator/health` answers 200 with `UP`. It pings the database and answers 503 with `DOWN` while the cluster cannot be reached. `GET /actuator/health/readiness` answers the same way, and is what a Kubernetes readiness probe uses; `GET /actuator/health/liveness` answers 200 while the process runs, whatever the database does.
2. The start-up logs show no database error, and `/setup` (or the board, on an install you moved) opens.
3. In Atlas, Collections shows a `skopax` database with its collections.

Skopax checks the database once at start, and when the cluster cannot be reached the process stops with a `pymongo.errors.ServerSelectionTimeoutError` after 3 seconds, so a container or pod then restarts in a loop. What the error says depends on the cause:

- **The IP is not on the access list.** The error ends with `Timeout: 3.0s` and a topology description whose servers show an error for each of the cluster's hosts, such as a timeout or a TLS handshake failure, instead of a rejection message. A timeout from every host almost always means the egress address is not on the list. Check Network Access, and remember that the address may differ from the one you expected (a NAT, a proxy, or a node in another zone).
- **A wrong cluster host.** An error that names the `_mongodb._tcp` DNS name of the cluster, or a resolution failure, means the host part of the address is misspelled, or the machine cannot reach DNS. Copy the address again from Connect.
- **A wrong user or password.** A different error, with the text `Authentication failed` (or `bad auth`), appears once the cluster is reached. Check the user, the password and its percent codes. A `mongodb+srv://` address gets `authSource=admin` from Atlas itself; add it only if you build a plain `mongodb://` address by hand.
- **A missing privilege.** An error with the text `not authorized` names the command and the database: the user lacks `readWrite` on `skopax`, or the database name in the address differs from the role's.

While Skopax runs, a cluster that becomes unreachable (a changed access list entry, a free cluster that Atlas paused) shows as `DOWN` on `/actuator/health`, until the cluster is back.

## Watching your own Atlas clusters

Skopax can also watch the Atlas clusters you run for other things, as an integration: see the MongoDB Atlas section of [Integrations](plugins.md#mongodb-atlas). It is separate from the database Skopax itself runs on.
