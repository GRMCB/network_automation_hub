# Network Automation Hub: backbone config generation

A small, runnable model of a backbone config generation system. It renders standardized
device configs from shared sources of truth, then hands them to a deployment workflow. The SoT
models the Junos backbone in *Junos Backbone Design: 5 DCs and 5 Edge PoPs*, and `out/` holds
the complete generated configuration for its 30 routers.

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
       Junos templates -> configs            confgen/templates/junos/
                   |
       deploy workflow: precheck, diff approval, push, postcheck, rollback
       drift workflow: daily, report + email                         workflows/
```

## The network

| Layer | Routers | Generated |
|---|---|---|
| BB (`dcN-bb1`, `dcN-bb2`), PTX on Junos OS Evolved | 10 | transit; `dc1-bb1` and `dc3-bb2` are the route reflectors |
| BR (`dcN-br1`, `dcN-br2`), MX | 10 | PE: VRF PROD with eBGP to the DC fabric |
| Edge (`popN-er1`, `popN-er2`), MX | 10 | transit and IXP peering |

- **WAN:** ring A joins the `bb1` routers (A1 to A5) and ring B the `bb2` routers (B1 to B5), so
  every DC pair has one direct link. Each PoP uplinks to two DCs (U1 to U10). Inside a DC, `bb1`
  and `bb2` share a 2 × 100G bundle (`ae0`) and each BR connects to both BBs.
- **Underlay:** IS-IS Level 2 with SR-MPLS (SRGB 800000, range 4096) and TI-LFA. Metrics: 10
  inside a site, 1000 on WAN links, 5000 on PoP uplinks.
- **Overlay:** iBGP in AS 65000 through two route reflectors, with add-path to the edge routers.
  BRs carry VPN routes, edge routers internet routes with next-hop self.

Each config is complete apart from secrets: system services (DNS, NTP and TACACS servers from the
KV store), interfaces and bundles, MPLS, IS-IS with SR and TI-LFA, BGP, VRFs, and the edge
policies. Not generated, by design: the root password, the TACACS shared key and any BGP or IS-IS
authentication.

`tests/test_design.py` rebuilds the IS-IS topology from the generated configs and checks it
against the design: each DC pair's direct link (BR-to-BR metric 1020), the two-hop reroute for
every WAN link failure (metric 2020), the ring fallback when a BB fails, that no DC traffic
transits a PoP, and the SR labels.

**Decisions this repo made where the design leaves them open:**

- **Edge policy.** The design leaves transit and peering policy to be written. Edge routers get a
  minimal, safe placeholder: drop bogons and routes longer than /24, local preference 200 for IXP
  and 100 for transit, and announce only `public_prefixes`, here a documentation range. Replace it
  before production; RPKI, max-prefix and DDoS handling are still open.
- **External addresses and ASNs.** Fabric links use 172.16.N.0/29 split into /31s, one per BR
  port. Transit and IXP addresses (RFC 5737) and ASNs (RFC 5398) are documentation placeholders.
  DC fabric ASNs 65102 to 65105 follow the design's proposal.
- **Not lab-tested.** As the design says, run `commit check` on your platform and release.

## Quick start (local)

```sh
python3 -m venv .venv && .venv/bin/pip install -e '.[test]'
source .venv/bin/activate

confgen validate           # check SoT, IPAM and KV references; render nothing
confgen explain dc1-br1    # each resolved setting and the layer that set it
confgen build              # publish out/<device>.cfg, out/<device>.yml and out/manifest.json
confgen status             # the current published build
confgen diff --base main   # how your SoT edits change each device's config
confgen serve              # the HTTP API on 127.0.0.1:8080 (docs at /docs)
pytest
```

Try the simulated workflows:

```sh
confgen-workflows lab-init            # seed lab/ with today's intended configs
# change something: sim/kv.yml (an NTP server), sot/links.yml (a metric), or hand-edit lab/pop1-er1/running.cfg
confgen-workflows drift               # reports/drift-<date>.md and reports/outbox/drift-<date>.eml
confgen-workflows deploy dc1-bb1      # shows the diff and asks for approval
confgen-workflows --api http://127.0.0.1:8080 deploy dc1-bb1   # fetch the pinned build from the API instead
# set break_on_commit: true in lab/dc1-bb1/state.yml to watch postcheck fail and roll back
```

## Making a change: adding a link

This walks through adding a third uplink for PoP1, U11: dc2-bb1 `et-0/0/7` to pop1-er1
`et-0/0/2`, from a branch to a merged PR. Other changes, such as a device, an override or a
metric, follow the same steps.

**1. Start from an up-to-date `main` on a new branch**

```sh
source .venv/bin/activate            # gives you the confgen command
git switch main && git pull
git switch -c add-pop1-uplink-u11
```

**2. Check the ports and the prefix are free.** No output means free.

```sh
grep -nE "device: dc2-bb1, port: et-0/0/7|device: pop1-er1, port: et-0/0/2" sot/links.yml
grep -n "10.2.0.20/" sim/ipam.yml
```

**3. Add the link to `sot/links.yml`.** Define it once, with both ends:

```yaml
- id: U11
  a: {device: dc2-bb1, port: et-0/0/7}
  b: {device: pop1-er1, port: et-0/0/2}
```

You don't set the metric: the link joins a DC and a PoP, so it is an uplink and takes the uplink
metric (5000) from `sot/global.yml`. Set `isis_metric` on the link, or on one end for an
asymmetric metric, only when this link should differ. For a bundle, name the `aeN` port and list
its `members` on both ends.

**4. Allocate its /31 in IPAM.** Here that means adding it under `links:` in `sim/ipam.yml`,
keyed by the link id. With a real IPAM this is an allocation in IPAM, not an edit in this repo.

```yaml
  U11: 10.2.0.20/31
```

**5. Validate.** Every problem is listed at once: a reused port or bundle member, an unknown
device, a missing or wrong-size IPAM prefix, an MTU mismatch between the two ends, a typo in a key.

```sh
confgen validate                     # ok: 30 devices, 51 links
```

**6. See what the change does to the configs**

```sh
confgen diff --base main
```

Expect dc2-bb1 to gain `et-0/0/7` and pop1-er1 `et-0/0/2`, each with the description
`U11 to ...`, its address, MPLS, and IS-IS with metric 5000 and TI-LFA, and no other router to
change. If something else changes, find out why before going further. Then run the tests:
`tests/test_design.py` fails if the change breaks the design's routing, for example a metric that
pulls DC traffic through a PoP.

**7. Regenerate `out/` and run the tests.** `out/` is committed, and a test fails if it doesn't
match the SoT.

```sh
confgen build
pytest -q
```

**8. Commit and push the branch**

```sh
git add sot/links.yml sim/ipam.yml out/
git commit -m "Add PoP1 uplink U11 (dc2-bb1 et-0/0/7 to pop1-er1 et-0/0/2)"
git push -u origin add-pop1-uplink-u11
```

**9. Open the PR** from the link `git push` prints, or from the repo page on GitHub. The
[PR workflow](#on-pull-requests) runs `confgen validate` and the tests, and posts the
per-device config diff as a comment, the same diff as step 6.

**10. After review, merge on GitHub and clean up**

```sh
git switch main && git pull
git branch -d add-pop1-uplink-u11
```

Merging changes no device. It only changes what Config Gen generates. On an installed service,
update the SoT under `/var/lib/confgen/sot` and run `confgen build`, or call `POST /build`, to
publish a new build. Nothing syncs the server from GitHub automatically yet. Devices change only
when a deploy workflow runs: `confgen-workflows deploy dc2-bb1 pop1-er1` shows each router's
diff, asks for approval, pushes, and runs the postchecks.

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

Each side is rendered with its own code, SoT and `sim/` data, as it is in git (`confgen build
--out`, then `confgen diff --base-dir`). So the diff shows everything the PR changes: templates,
the SoT, and the IPAM and KV entries that go with it, such as a new link's prefix. If `main`
fails to build, the comment includes its errors. With live IPAM and KV systems, both sides would
read the same live data instead.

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
curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8080/devices/dc1-bb1/config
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
  global.yml        layer 1: defaults for every router (ASN, MTU, metrics, SR, BGP, VRFs, edge policy)
  roles/<role>.yml  layer 2: bb, br, er (platform, external ports)
  sites.yml         DCs and PoPs: site number and peer ASNs
  devices.yml       routers: role, site, route reflector, and layer 3: overrides
  links.yml         each link once, with both ends
```

Every model rejects unknown keys, so a typo is an error.

**Layering.** Settings merge global, then role, then device overrides; nested blocks such as
`link_metrics` merge key by key, so an override can change one value and keep the rest. Each
override needs a `reason`. An override that changes nothing is reported as a warning, so
overrides don't pile up. `confgen explain <device>` shows the layer behind every value. For
example, roles set the platform (PTX for BB, MX for BR and edge), and the BR and edge roles define
their external ports: the two DC fabric ports in VRF PROD, or a transit and an IXP port.

**Derived, not typed.** Most of each config is worked out rather than written down:

| Value | From |
|---|---|
| Interface addresses | IPAM, by link id (end `a` takes the even address) or `<device>:<port>` for external ports |
| IS-IS metric | the link kind, from the two ends' sites: inside a site, DC to DC (wan), DC to PoP (uplink) |
| Description label | WAN links and uplinks start with their link id: `A1 to dc2-bb1 et-0/0/5` |
| IS-IS NET | the loopback: 10.255.1.1 gives 49.0001.0102.5500.1001.00 |
| SR node index | site number × 100 + last loopback octet: dc1-br1 is 111, pop1-er2 is 1102 |
| BGP sessions | the role and the route reflectors in `devices.yml` |
| VRF RD and route target | `<loopback>:<id>` and `target:<asn>:<id>`, from `vrfs` |
| eBGP peer ASN | the site's `peer_asns` for the port's kind |
| LAG member syntax | the platform: `ether-options` on PTX, `gigether-options` on MX |

**References, not copies.** `services` holds KV keys such as `ntp: ntp/global`; the server
lists are fetched at build time. Addresses are not in the SoT at all: IPAM holds them and Config
Gen never allocates.

**Links.** Each link appears once, so its two ends can't disagree. Asymmetric cases use explicit
fields:

- Metric for each end: the end's `isis_metric`, else the link's, else the layered metric for the
  link's kind.
- MTU: the link's `mtu` if set. Otherwise both devices must resolve to the same MTU, or the build fails.

## Checks before anything renders

`confgen validate`, `GET /validate` and every build report all problems at once:

- YAML: types, ranges, required fields, unknown keys, overrides without a reason, a fabric
  port without a VRF, a bundle without members
- Cross-references: unknown devices or sites, a port or bundle member used twice, duplicate link
  ids, a router in the wrong kind of site (BB and BR in a DC, edge in a PoP), a route reflector
  that isn't a BB, no route reflector at all
- Layers: a setting that no layer provides
- IPAM: missing loopback or link prefix, a prefix that isn't a /31, a loopback outside its site's
  10.255.<site>.0/24, a missing external address
- SR: a node index that is used twice or doesn't fit the SRGB
- External ports: a port also used by a link, the wrong role for its kind, a site without the
  peer ASN, an unknown VRF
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
  modules/          system, interfaces (links, bundles, external ports), routing (IS-IS/SR, BGP, VRFs)
  templates/junos/  one file per section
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
