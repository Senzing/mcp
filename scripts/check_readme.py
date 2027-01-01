#!/usr/bin/env python3
"""Check that every way README.md tells a client to connect points at the real endpoint.

The endpoint is read from server.json (remotes[0].url) — the same manifest the MCP registry
publishes — so the README cannot drift from it. Checks:

* every ```json / ```toml block parses;
* every one-click install link (VS Code, VS Code Insiders, Visual Studio, Cursor) decodes to a
  config whose URL is the endpoint;
* every URL on the endpoint's host that a client would connect to (bare host, /mcp…, /sse…)
  is exactly the endpoint.

With --site [URL], also fetches the server's home page (by default the endpoint's origin), which carries the same
install steps, and checks that the two agree: the same one-click links and directory listings in
both, and every README command and config block on the page.

Exits 1 with one line per problem.
"""
import base64
import html
import json
import pathlib
import re
import sys
import tomllib
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
ENDPOINT = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))["remotes"][0]["url"]
HOST = urllib.parse.urlparse(ENDPOINT).netloc

problems: list[str] = []


def check_blocks() -> int:
    blocks = re.findall(r"^```(json|toml)\n(.*?)^```", README, flags=re.M | re.S)
    for lang, body in blocks:
        try:
            if lang == "json":
                json.loads(body)
            else:
                tomllib.loads(body)
        except (ValueError, tomllib.TOMLDecodeError) as err:
            problems.append(f"{lang} block does not parse: {err}\n{body}")
    return len(blocks)


def install_config(link: str) -> dict:
    parsed = urllib.parse.urlparse(link)
    query = urllib.parse.parse_qs(parsed.query)
    if parsed.netloc.endswith("vscode.dev") or parsed.netloc == "kiro.dev":
        return json.loads(query["config"][0])
    if parsed.netloc == "aka.ms":
        return json.loads(urllib.parse.unquote(parsed.query))
    if parsed.netloc == "cursor.com":
        return json.loads(base64.b64decode(query["config"][0]))
    raise ValueError(f"unknown install link host {parsed.netloc}")


INSTALL_LINK = (
    r"https://(?:insiders\.)?vscode\.dev/redirect/mcp/install\?[^\s\"')]+"
    r"|https://aka\.ms/vs/mcp-install\?[^\s\"')]+"
    r"|https://cursor\.com/[a-z/]*install-mcp\?[^\s\"')]+"
    r"|https://kiro\.dev/launch/mcp/add\?[^\s\"')]+"
)
LISTING_LINK = (
    r"https://claude\.ai/directory/[^\s\"')]+"
    r"|https://chatgpt\.com/plugins/[^\s\"')]+"
    r"|https://marketplace\.microsoft\.com/[^\s\"')]+"
)
COMMAND = r"(?:claude|codex|gemini) mcp add [^`<\n]+"


def check_install_links() -> int:
    links = re.findall(INSTALL_LINK, README)
    for link in links:
        try:
            url = install_config(link).get("url")
        except (ValueError, KeyError, json.JSONDecodeError) as err:
            problems.append(f"install link does not decode ({err}): {link}")
            continue
        if url != ENDPOINT:
            problems.append(f"install link points at {url!r}, not {ENDPOINT}: {link}")
    return len(links)


def looks_like_endpoint(url: str) -> bool:
    """A URL on the endpoint's host that a client would connect to: the bare host, or a path
    under /mcp or /sse. Other pages on the host (e.g. /privacy) are ordinary links that the
    link checker covers."""
    path = urllib.parse.urlparse(url).path
    return path in ("", "/") or path.startswith(("/mcp", "/sse"))


def check_endpoint_mentions() -> int:
    mentions = [
        url.rstrip(".,")
        for url in re.findall(rf"https://{re.escape(HOST)}[^\s\"'`)<>\]]*", README)
    ]
    endpoints = [url for url in mentions if looks_like_endpoint(url)]
    for url in endpoints:
        if url != ENDPOINT:
            problems.append(f"endpoint mention {url!r} is not {ENDPOINT}")
    return len(endpoints)


def parse_block(text: str) -> str | None:
    """A config block in one canonical form, or None if it is not JSON or TOML."""
    for parse in (json.loads, tomllib.loads):
        try:
            return json.dumps(parse(text), sort_keys=True)
        except ValueError:  # both decode errors are ValueErrors
            continue
    return None


def link_key(link: str) -> str:
    """Where a link installs from and what it installs, whatever its encoding."""
    return f"{urllib.parse.urlparse(link).netloc} {json.dumps(install_config(link), sort_keys=True)}"


def check_site(origin: str) -> None:
    request = urllib.request.Request(origin, headers={"User-Agent": "readme-site-check"})
    with urllib.request.urlopen(request, timeout=30) as response:
        raw = response.read().decode("utf-8")
    page = html.unescape(raw)

    for what, pattern, key in (
        ("one-click install link", INSTALL_LINK, link_key),
        ("directory listing", LISTING_LINK, str),
    ):
        ours = {key(link) for link in re.findall(pattern, README)}
        theirs = {key(link) for link in re.findall(pattern, page)}
        problems.extend(f"{what} in README.md but not on {origin}: {k}" for k in sorted(ours - theirs))
        problems.extend(f"{what} on {origin} but not in README.md: {k}" for k in sorted(theirs - ours))

    on_page = {c.strip() for c in re.findall(COMMAND, page)}
    for command in sorted({c.strip() for c in re.findall(COMMAND, README)} - on_page):
        problems.append(f"command in README.md but not on {origin}: {command}")

    pres = re.findall(r"<pre[^>]*>(.*?)</pre>", raw, flags=re.S)
    page_blocks = {parse_block(html.unescape(body)) for body in pres}
    for _, body in re.findall(r"^```(json|toml)\n(.*?)^```", README, flags=re.M | re.S):
        if parse_block(body) not in page_blocks:
            problems.append(f"config block in README.md but not on {origin}:\n{body}")


blocks = check_blocks()
links = check_install_links()
mentions = check_endpoint_mentions()
if links == 0:
    problems.append("no one-click install links found — the pattern list is out of date")
if sys.argv[1:2] == ["--site"]:
    check_site(sys.argv[2] if len(sys.argv) > 2 else f"https://{HOST}/")
for p in problems:
    print(f"FAIL: {p}")
print(f"{blocks} code blocks, {links} install links, {mentions} endpoint mentions checked "
      f"against {ENDPOINT}: {'FAILED' if problems else 'ok'}")
sys.exit(1 if problems else 0)
