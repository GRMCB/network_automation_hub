"""Hostname and shared services. Server lists come from the KV datastore, never from the SoT."""
from ..schema import DnsService, ServerList, System
from . import BuildContext


def build(ctx: BuildContext) -> System:
    keys = ctx.settings.services
    dns = DnsService.model_validate(ctx.kv.get(keys.dns))
    return System(
        hostname=ctx.name,
        site=ctx.device.site,
        domain=dns.domain,
        dns_servers=dns.servers,
        ntp_servers=ServerList.model_validate(ctx.kv.get(keys.ntp)).servers,
        tacacs_servers=ServerList.model_validate(ctx.kv.get(keys.tacacs)).servers,
    )
