"""Command line for the simulated workflow system.

    confgen-workflows lab-init               seed lab/ with the intended configs
    confgen-workflows deploy bb1 edge2       deploy one device at a time, approving each diff
    confgen-workflows deploy --all --yes     deploy everything without prompting
    confgen-workflows drift                  write today's drift report and email

Intended configs come from the Config Gen API when --api is given (or $CONFGEN_API_URL),
pinned to one build. Otherwise they are rendered locally from the SoT in confgen.toml.
"""
import argparse
import os
import sys
from pathlib import Path

from pydantic import ValidationError

from confgen.config import ConfigError, load
from confgen.generate import BuildError
from confgen.loader import LoadError

from . import drift
from .deploy import deploy
from .lab import Lab
from .source import SourceError, from_api, from_local


def _args(argv):
    p = argparse.ArgumentParser(prog="confgen-workflows", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-c", "--config", type=Path, help="confgen config file, for local rendering")
    p.add_argument("--api", default=os.environ.get("CONFGEN_API_URL"), help="Config Gen API, e.g. http://confgen:8080")
    p.add_argument("--token", default=os.environ.get("CONFGEN_API_TOKEN"), help="API bearer token (or $CONFGEN_API_TOKEN)")
    p.add_argument("--lab", type=Path, default=Path("lab"))
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("lab-init", help="seed lab/ with the intended configs")
    d = sub.add_parser("deploy", help="run the deployment workflow")
    d.add_argument("hosts", nargs="*")
    d.add_argument("--all", action="store_true", help="every device in the build")
    d.add_argument("--yes", action="store_true", help="approve every diff without prompting")
    r = sub.add_parser("drift", help="run the drift detection workflow")
    r.add_argument("--reports", type=Path, default=Path("reports"))
    return p.parse_args(argv)


def _prompt(host: str, diff: str) -> bool:
    print(diff, end="")
    return input(f"Push this diff to {host}? [y/N] ").strip().lower() == "y"


def main(argv=None) -> int:
    args = _args(argv)
    try:
        build_id, intended = from_api(args.api, args.token) if args.api else from_local(load(args.config))
    except (ConfigError, SourceError, LoadError, ValidationError, BuildError) as e:
        print(f"error: could not get intended configs, nothing deployed:\n{e}", file=sys.stderr)
        return 1
    print(f"intended configs: build {build_id} ({'API ' + args.api if args.api else 'rendered locally'})")
    lab = Lab(args.lab)

    if args.cmd == "lab-init":
        lab.init(intended)
        print(f"seeded {len(intended)} devices in {args.lab}/")
        return 0

    if args.cmd == "drift":
        found = drift.detect(lab, intended)
        page, mail = drift.report(found, args.reports)
        print(f"{len(found)} device(s) drifted; report {page}, email {mail}")
        return 0

    hosts = sorted(intended) if args.all else args.hosts
    unknown = [h for h in hosts if h not in intended]
    if not hosts or unknown:
        print(f"error: give hosts from the build or --all (unknown: {', '.join(unknown) or 'none'})", file=sys.stderr)
        return 1
    approve = (lambda host, diff: (print(diff, end=""), True)[1]) if args.yes else _prompt
    try:
        results = deploy(lab, intended, hosts, approve)
    except KeyError as e:
        print(f"error: {e.args[0]}", file=sys.stderr)
        return 1
    for r in results:
        print(f"{r.host}: {r.status}" + (f" ({r.detail})" if r.detail else ""))
    return 0 if all(r.status in ("deployed", "no-change") for r in results) else 1
