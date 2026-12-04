"""Readable error lines for people (CLI output, PR comments, API responses)."""
from pydantic import ValidationError


def describe(e: Exception) -> list[str]:
    """One line per problem, without pydantic's dump of the whole input."""
    if isinstance(e, ValidationError):
        lines = []
        for err in e.errors():
            where = ".".join(str(p) for p in err["loc"]) or e.title
            # A model validator may report several problems in one message, one per line.
            for msg in err["msg"].removeprefix("Value error, ").split("\n"):
                lines.append(f"{where}: {msg.strip()}" if err["loc"] else msg.strip())
        return lines
    errors = getattr(e, "errors", None)
    return list(errors) if isinstance(errors, list) else [str(e)]
