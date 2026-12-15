from __future__ import annotations

import argparse
import json
import os
import sys

from github_enterprise_server_collector import __version__
from github_enterprise_server_collector.github import (
    Client,
    CollectorError,
    api_base_url,
    collect,
)
from github_enterprise_server_collector.output import (
    PublicationError,
    check_dependencies,
    destination,
    publish,
)

TOKEN_VARIABLE = "GHES_SITE_ADMIN_TOKEN"


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(
        prog="github-enterprise-server-collector",
        description=(
            "Collect personal access token metadata from GitHub Enterprise Server "
            f"and publish a complete snapshot. Reads the token from {TOKEN_VARIABLE}."
        ),
    )
    result.add_argument("--version", action="version", version=__version__)
    result.add_argument(
        "--server-url",
        required=True,
        help="https:// URL of the instance, or of a proxy in front of its API",
    )
    result.add_argument(
        "--output",
        required=True,
        help="Local file path, s3://bucket/key, or gs://bucket/key",
    )
    result.add_argument(
        "--omit-notes",
        action="store_true",
        help="Leave out token notes, which can contain sensitive text",
    )
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        token = os.environ.get(TOKEN_VARIABLE, "").strip()
        if not token:
            raise CollectorError(
                f"Set {TOKEN_VARIABLE} to the site administrator's token."
            )
        target = destination(args.output)
        check_dependencies(target)
        snapshot = collect(
            Client(api_base_url(args.server_url), token),
            include_notes=not args.omit_notes,
            warn=lambda message: print(f"Warning: {message}", file=sys.stderr),
        )
        data = (
            json.dumps(snapshot, ensure_ascii=False, allow_nan=False, sort_keys=True)
            + "\n"
        ).encode("utf-8")
        publish(target, data)
    except (CollectorError, PublicationError) as error:
        print(f"Collection failed: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Collection interrupted.", file=sys.stderr)
        return 130
    except Exception:
        print(
            "Collection failed unexpectedly; raw provider data has been suppressed.",
            file=sys.stderr,
        )
        return 1
    print(
        f"Published a complete snapshot of {len(snapshot['personal_access_tokens'])} "
        "personal access tokens.",
        file=sys.stderr,
    )
    return 0
