#!/usr/bin/env -S uv run --script
"""Check some prices."""
import argparse
import dataclasses as dcl
import difflib
import json
import re
import time
from pathlib import Path

import requests
import rich.console
from fake_useragent import UserAgent  # ty: ignore[import-not-found]

THIS = Path(__file__)
HOUR = 60 * 60

PRE_MARKER = '"articleListsSettings":'
POST_MARKER = ',"filterSettings":'


class _SameDifferenceError(Exception):
    ...


@dcl.dataclass
class _Product:
    manufacturer: str
    model: str
    price: int


def _get_browser_headers() -> dict[str, str]:
    ua = UserAgent()
    return {
        "User-Agent": ua.random,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate, br",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Cache-Control": "max-age=0",
    }


def _parse_cli() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("-u", "--url")
    parser.add_argument("-b", "--basename", type=Path, default=THIS)
    parser.add_argument("-f", "--force", action="store_true")
    parser.add_argument("-H", "--no-headers", action="store_true")
    parser.add_argument("-v", "--verbose", action="store_true")
    return parser.parse_args()


def _should_get(args: argparse.Namespace, local: Path) -> bool:
    if args.force:
        return True

    curr_time = time.time()
    try:
        prev_time = local.stat().st_mtime
        return curr_time >= prev_time + (4 * HOUR)
    except FileNotFoundError:
        return True


def main() -> None:
    """Check some prices."""
    args = _parse_cli()

    console = rich.console.Console()

    url_path = args.basename.with_suffix(".url")
    html_path = args.basename.with_suffix(".html")
    report_path = args.basename.with_suffix(".report.txt")

    if not _should_get(args, html_path):
        html = html_path.read_text()
    else:
        console.print("Writing", html_path)
        session = requests.Session()
        if not args.no_headers:
            session.headers.update(_get_browser_headers())

        url = args.url or url_path.read_text().strip()
        r = session.get(url)
        r.raise_for_status()

        html = r.text
        with html_path.open("wt") as fobj:
            fobj.write(html)

    pre_index = html.find(PRE_MARKER)
    post_index = html.find(POST_MARKER)
    if not 0 < pre_index < post_index:
        console.print("This is not what I expected")
        return

    data = json.loads(html[pre_index + len(PRE_MARKER):post_index])
    articles = data["articles"]
    with html_path.with_suffix(".json").open("w") as fobj:
        json.dump(articles, fobj, ensure_ascii=False, indent=2)

    prods = [
        _Product(
            manufacturer=a["manufacturer"],
            model=a["model"],
            price=int(float(a["price"]["primary"]["rawPrice"])),
        )
        for a in articles
        if a["availability"]["isAvailable"]
    ]
    prods.sort(key=lambda p: (-p.price, p.manufacturer, p.model))

    curr_lines = [
        f"{p.manufacturer:<20} {p.model:<40} €{p.price}\n" for p in prods
    ]
    curr_report = "".join(curr_lines)
    try:
        prev_report = report_path.read_text()
        if prev_report == curr_report:
            raise _SameDifferenceError
        report_path.write_text(curr_report)

        prev_lines = prev_report.splitlines(keepends=True)
        differ = difflib.Differ(charjunk=difflib.IS_CHARACTER_JUNK)
        delta = differ.compare(prev_lines, curr_lines)
        report = "".join(
            _pretty_diff(line)
            for line in delta
        )
        report = re.sub(r"(.*)(B-Stock)(.*)", r"[b]\1[r]\2[/r]\3[/b]", report)
    except (FileNotFoundError, _SameDifferenceError):
        report = f"[i]NO NEWS IN {report_path}[/i]"
        if args.verbose:
            report = f"{curr_report}\n{report}"
    console.print(report)


def _pretty_diff(line: str) -> str:
    if not line:
        return line

    match line[0]:
        case " ":
            return line
        case "+":
            return f"[green]{line}[/green]"
        case "-":
            return f"[red]{line}[/red]"
        case _:
            return f"[blue]{line}[/blue]"


if __name__ == "__main__":
    main()

# /// script
# requires-python = ">=3.15"
# dependencies = ["requests", "fake_useragent", "rich"]
# ///
