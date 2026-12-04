# Network Automation Hub: backbone config generation

A small, runnable model of a backbone config generation system. It renders standardized
device configs from shared sources of truth, then hands them to a deployment workflow.

The focus is **Config Gen**. The systems around it are simulated:

| Real system | Here |
|---|---|
| YAML SoT in Git | `sot/` (real) |
| IPAM, authoritative for addressing | `sim/ipam.yml`, read through `confgen/sources.py` |
| KV datastore for TACACS, DNS and NTP servers | `sim/kv.yml`, read through `confgen/sources.py` |
| Temporal-based orchestration | `workflows/engine.py`: activities with retries and history, run in-process; fetches configs from the API |
| Devices over NETCONF | `workflows/lab.py`: folders under `lab/` with a running config and fault switches |

```
 sot/ (YAML)      IPAM        KV datastore
      \            |            /
       schema + cross-reference checks       confgen/schema.py, checks.py
                   |
       layering: global > role > device      confgen/layering.py
                   |
       feature modules -> device model       confgen/modules/
                   |
       vendor templates -> configs           confgen/templates/{eos,junos}/
                   |
       deploy workflow: precheck, diff approval, push, postcheck, rollback
       drift workflow: daily, report + email                         workflows/
```

## Quick start (local)

```sh
python3 -m venv .venv && .venv/bin/pip install -e '.[test]'
source .venv/bin/activate

confgen validate           # check SoT, IPAM and KV references; render nothing
confgen explain edge2      # each resolved setting and the layer that set it
confgen build              # publish out/<device>.cfg, out/<device>.yml and out/manifest.json
confgen status             # the current published build
confgen diff --base main   # how your SoT edits change each device's config
confgen serve              # the HTTP API on 127.0.0.1:8080 (docs at /docs)
pytest
```

Try the simulated workflows:

```sh
confgen-workflows lab-init            # seed lab/ with today's intended configs
# change something: sim/kv.yml (an NTP server), sot/links.yml (a metric), or hand-edit lab/edge1/running.cfg
confgen-workflows drift               # reports/drift-<date>.md and reports/outbox/drift-<date>.eml
confgen-workflows deploy bb1          # shows the diff and asks for approval
confgen-workflows --api http://127.0.0.1:8080 deploy bb1   # fetch the pinned build from the API instead
# set break_on_commit: true in lab/bb1/state.yml to watch postcheck fail and roll back
```

## Making a change: adding a link

This walks through adding a second link between bb1 and edge1 (bb1 `Ethernet5` to edge1
`et-0/0/2`), from a branch to a merged PR. Other changes, such as a device, an override or a
metric, follow the same steps.

**1. Start from an up-to-date `main` on a new branch**

```sh
source .venv/bin/activate            # gives you the confgen command
git switch main && git pull
git switch -c add-bb1-edge1-link-2
```

**2. Check the ports and the prefix are free.** No output means free.

```sh
grep -nE "device: bb1, port: Ethernet5|device: edge1, port: et-0/0/2" sot/links.yml
grep -n "10.0.1.8/" sim/ipam.yml
```

**3. Add the link to `sot/links.yml`.** Define it once, with both ends:

```yaml
- id: bb1-edge1-2
  a: {device: bb1, port: Ethernet5}
  b: {device: edge1, port: et-0/0/2}
```

Leave out `isis_metric` and `mtu` to inherit each device's layered values. Set them on the
link, or on one end for an asymmetric metric, only when this link should differ.

**4. Allocate its /31 in IPAM.** Here that means adding it under `links:` in `sim/ipam.yml`,
keyed by the link id. With a real IPAM this is an allocation in IPAM, not an edit in this repo.

```yaml
  bb1-edge1-2: 10.0.1.8/31
```

**5. Validate.** Every problem is listed at once: a reused port, an unknown device, a missing
or wrong-size IPAM prefix, an MTU mismatch between the two ends, a typo in a key.

```sh
confgen validate                     # ok: 4 devices, 6 links
```

**6. See what the change does to the configs**

```sh
confgen diff --base main
```

Expect bb1 to gain `interface Ethernet5` and edge1 to gain `et-0/0/2`, each with its address,
MTU and IS-IS settings, and no other device to change. If something else changes, find out why
before going further.

**7. Regenerate `out/` and run the tests.** `out/` is committed, and a test fails if it doesn't
match the SoT.

```sh
confgen build
pytest -q
```

**8. Commit and push the branch**

```sh
git add sot/links.yml sim/ipam.yml out/
git commit -m "Add a second bb1-edge1 link (bb1 Ethernet5 to edge1 et-0/0/2)"
git push -u origin add-bb1-edge1-link-2
```

**9. Open the PR** from the link `git push` prints, or from the repo page on GitHub. The
[PR workflow](#on-pull-requests) runs `confgen validate` and the tests, and posts the
per-device config diff as a comment, the same diff as step 6.

**10. After review, merge on GitHub and clean up**

```sh
git switch main && git pull
git branch -d add-bb1-edge1-link-2
```

Merging changes no device. It only changes what Config Gen generates. On an installed service,
update the SoT under `/var/lib/confgen/sot` and run `confgen build`, or call `POST /build`, to
publish a new build. Nothing syncs the server from GitHub automatically yet. Devices change only
when a deploy workflow runs: `confgen-workflows deploy bb1 edge1` shows each device's diff, asks
for approval, pushes, and runs the postchecks.

## Reviewing a SoT change

A YAML diff alone doesn't show what a change does to devices. `confgen diff` renders two
versions and prints the per-device config diff:

```sh
confgen diff --base origin/main                  # your working tree vs main
confgen diff --base v1 --head v2                 # two commits or tags
confgen diff --base origin/main --format markdown
```

Both sides use the same code and the same IPAM and KV data, so the diff shows only what the SoT
change does, not a KV edit or a template change made in the meantime. Exit status: 0 when both
sides build (with or without changes), 1 when either side fails to build, 2 for a bad ref.

### On pull requests

[`.github/workflows/pr.yml`](.github/workflows/pr.yml) runs on every pull request to `main`:

- **checks**: `confgen validate` and `pytest`.
- **config-diff**: renders `main` and the PR merged into `main`, and posts the per-device diff as
  a PR comment, updated on each push. The full diff is also in the job summary. If either side
  fails to build, the comment lists the errors and the check fails.

Each side is rendered with its own code (`confgen build --out`, then `confgen diff --base-dir`),
so a PR that changes templates shows their effect too. Both sides read the PR's `sim/` data,
which stands in for the live IPAM and KV systems.

If the SoT moves to its own repo, the same job works there: install a pinned confgen version for
both sides and run `confgen diff --base origin/main`. Committed `out/` files are then no longer
needed for review.

## Running as a service on Linux

Needs a systemd host with Python 3.11+ and venv support (Debian/Ubuntu: `apt install python3-venv`).
From a checkout:

```sh
sudo ./deploy/install.sh
sudo usermod -aG confgen $USER        # log in again; group members can run confgen build etc.
```

| What | Where |
|---|---|
| Code (virtualenv) | `/opt/confgen/venv`; `confgen` and `confgen-workflows` linked into `/usr/local/bin` |
| Config, shared by the CLI and the service | `/etc/confgen/confgen.toml` |
| API token (generated on first install) | `/etc/confgen/confgen.env` as `CONFGEN_API_TOKEN`, mode 640 root:confgen |
| SoT, simulated IPAM and KV, published builds | `/var/lib/confgen/{sot,sim,out}` |
| Service | `confgen.service`, running as the `confgen` user, hardened to write only under `/var/lib/confgen` |

Re-running `install.sh` upgrades the code and keeps your config, token, SoT and builds.
`deploy/uninstall.sh` removes the service and code; add `--purge` to delete the config and data too.
On first start the service publishes a build if there is none. If that build fails, the service
still starts and the error is in `journalctl -u confgen`.

The API listens on 127.0.0.1 by default. To reach it from other hosts, set `host = "0.0.0.0"`
in `/etc/confgen/confgen.toml` and restart. It serves plain HTTP, so put it behind a TLS reverse
proxy (nginx, Caddy) for anything beyond a lab.

### API

Every route except `/health` needs `Authorization: Bearer <token>` when a token is set.

| Route | Returns |
|---|---|
| `GET /health` | status and the current build id |
| `GET /build` | the current build's manifest: build id, SoT commit, input hash, per-device config sha256 |
| `POST /build` | renders from the SoT and publishes a new build; 422 with every error if checks fail, keeping the old build |
| `GET /validate` | runs every check without publishing |
| `GET /devices` | devices in the current build |
| `GET /devices/{name}` | the device model (`out/<name>.yml`) as JSON |
| `GET /devices/{name}/config` | the rendered config (`out/<name>.cfg`) as text, with `X-Build-Id`, `X-Config-Sha256` and an `ETag` |
| `GET /devices/{name}/explain` | resolved settings and the layer behind each |

```sh
TOKEN=$(sudo sed -n 's/^CONFGEN_API_TOKEN=//p' /etc/confgen/confgen.env)
curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8080/devices
curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8080/devices/bb1/config
```

Reads serve the last **published** build, not a fresh render. Every client sees the same pinned
artifact until someone runs a new build, so a config approved in a workflow is the config that
gets pushed. A build writes into a staging folder and swaps it into place in one step, so readers
never see half of one build and half of another. The build id is a hash of every input (SoT,
IPAM, KV, templates, version): identical inputs give the same id. A workflow fetching configs
should check that every config carries the same `X-Build-Id` and matches its sha256, as
`workflows/source.py` does.

## Source of truth

```
sot/
  global.yml        layer 1: defaults for every device
  roles/<role>.yml  layer 2: backbone, edge
  devices.yml       devices, with layer 3: overrides
  links.yml         each link once, with both ends
```

Every model rejects unknown keys, so a typo is an error.

**Layering.** Settings (`mtu`, `isis_metric`, `isis_instance`, `isis_area`, `services`) merge
global, then role, then device overrides. Each override needs a `reason`. An override that
changes nothing is reported as a warning, so overrides don't pile up. `confgen explain <device>`
shows the layer behind every value.

**References, not copies.** `services` holds KV keys such as `ntp: ntp/emea`. The server lists
are fetched at build time. Addresses are not in the SoT at all: IPAM holds each device's loopback
and each link's /31, keyed by link id. Config Gen reads IPAM and never allocates.

**Links.** Each link appears once, so its two ends can't disagree. Both interfaces are derived
from it: end `a` gets the lower address. Asymmetric cases use explicit fields:

- Metric for each end: the end's `isis_metric`, else the link's, else the device's layered value.
- MTU: the link's `mtu` if set. Otherwise both devices must resolve to the same MTU, or the build fails.

## Checks before anything renders

`confgen validate`, `GET /validate` and every build report all problems at once:

- YAML: types, ranges, required fields, unknown keys, overrides without a reason
- Cross-references: unknown devices, a port used twice, duplicate link ids
- Layers: a setting that no layer provides
- IPAM: missing loopback, missing link prefix, a prefix that isn't a /31
- KV: missing key, or a value of the wrong shape
- Links: MTU mismatch without an explicit link MTU

## Deployment (simulated)

`confgen-workflows deploy` deploys the **full intended state** rendered from the SoT, not individual
changes. The diff you approve therefore includes every undeployed change for that device,
including other people's, such as a pending NTP change in the KV store. Daily drift detection
keeps those pending changes visible.

| Failure mode | Handling |
|---|---|
| Bad or incomplete SoT data | Schema, cross-reference, IPAM and KV checks; nothing renders |
| Unexpected config change | Diff shown; approval required (`--yes` skips the prompt) |
| Device unhealthy before the change | Precheck fails and the workflow stops |
| Dropped NETCONF session | Activity retried (Temporal-style retry) |
| Postcheck fails | Rollback, alert, and the rollout stops |
| Rollback can't reach the device | Commit-confirmed reverts it on a real device; reported as failed |
| Manual change on a device | Drift workflow: report in `reports/`, email in `reports/outbox/` |
| Wide blast radius | One device at a time; stop at the first failure |

The real system also had drain/undrain, key and certificate rotation, and OS upgrade
workflows. They are out of scope here.

## Layout

```
confgen/            Config Gen
  schema.py         SoT, KV and device-model schemas
  loader.py         reads sot/
  layering.py       global > role > device merge, with provenance
  sources.py        IPAM and KV clients (simulated)
  checks.py         checks that need IPAM, KV or resolved layers
  modules/          system, interfaces, routing (loopback + IS-IS)
  templates/        eos/ and junos/, one file per section
  generate.py       pipeline: prepare, generate, render, publish (+ manifest)
  diff.py           confgen diff: per-device config diff between two SoT versions
  config.py         confgen.toml loading
  api.py            HTTP API
  cli.py            confgen command
workflows/          simulated orchestration: engine, lab devices, deploy, drift, API client
.github/workflows/  pr.yml: PR checks and the config diff comment
deploy/             install.sh, uninstall.sh, confgen.service, confgen.toml for /etc
sot/                the YAML source of truth
sim/                simulated IPAM and KV data
out/                generated configs, committed so changes are reviewed in Git (a test keeps them current)
tests/
```
