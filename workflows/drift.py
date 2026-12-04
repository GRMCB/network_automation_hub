"""Daily drift detection: compare each device's running config with the config generated from the SoT.

Drift means either someone changed the device by hand, or SoT changes have not been deployed yet.
The report is written to reports/ (standing in for the UI) and an email to reports/outbox/.
"""
from datetime import date
from email.message import EmailMessage
from pathlib import Path

from .deploy import unified_diff
from .engine import Workflow
from .lab import Lab

RECIPIENT = "netops@example.com"


def detect(lab: Lab, intended: dict[str, str], log=print) -> dict[str, str]:
    """Return {host: diff} for every device that differs. Unreachable devices are reported too."""
    wf = Workflow("drift", log=log)
    drift = {}
    for host in sorted(set(lab.hosts()) | set(intended)):
        if host not in intended:
            drift[host] = "device is in the lab but not in the SoT\n"
            continue
        if host not in lab.hosts():
            drift[host] = "device is in the SoT but not reachable in the lab\n"
            continue
        try:
            diff = wf.activity(f"compare:{host}", lambda h=host: unified_diff(lab.device(h).get_config(), intended[h], h))
        except Exception as e:
            diff = f"could not compare: {e}\n"
        if diff:
            drift[host] = diff
    return drift


def report(drift: dict[str, str], outdir: Path = Path("reports"), today: date | None = None) -> tuple[Path, Path]:
    today = today or date.today()
    outdir = Path(outdir)
    (outdir / "outbox").mkdir(parents=True, exist_ok=True)

    lines = [f"# Drift report {today.isoformat()}", ""]
    if not drift:
        lines.append("No drift: every device matches its generated config.")
    else:
        lines.append(f"{len(drift)} device(s) differ from their generated config: {', '.join(drift)}")
        for host, diff in drift.items():
            lines += ["", f"## {host}", "", "```diff", diff.rstrip("\n"), "```"]
    body = "\n".join(lines) + "\n"
    page = outdir / f"drift-{today.isoformat()}.md"
    page.write_text(body)

    msg = EmailMessage()
    msg["To"] = RECIPIENT
    msg["From"] = "confgen-drift@example.com"
    msg["Subject"] = f"[drift] {len(drift)} device(s) out of sync on {today.isoformat()}"
    msg.set_content(body)
    mail = outdir / "outbox" / f"drift-{today.isoformat()}.eml"
    mail.write_bytes(bytes(msg))
    return page, mail
