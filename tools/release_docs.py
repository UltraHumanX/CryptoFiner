"""Render release documentation from a manifest and this checkout's changelog."""
import argparse
import json
from pathlib import Path
import re

REPO = "https://github.com/UltraHumanX/CryptoFiner"
SOURCE = Path(__file__).resolve().parents[1] / "CHANGELOG.md"
PLATFORMS = ("Windows-x64", "macOS-arm64")
LABELS = {"Windows-x64": "Windows x64", "macOS-arm64": "macOS Apple Silicon"}
VERSION = r"\d+\.\d+\.\d+(?:-[A-Za-z0-9.]+)?"
STATE = re.compile(r"<!-- release-downloads: (.*?) -->", re.S)


def validate(data):
    if (not isinstance(data, dict) or not isinstance(data.get("version"), str)
            or not re.fullmatch(VERSION, data["version"])):
        raise ValueError("Invalid version")
    if data.get("channel") not in ("stable", "prerelease"):
        raise ValueError("Invalid channel")
    if not isinstance(data.get("commit"), str) or not re.fullmatch(r"[0-9a-fA-F]{40}", data["commit"]):
        raise ValueError("Expected a full source commit")
    assets = data.get("assets")
    if not isinstance(assets, list) or len(assets) != len(PLATFORMS):
        raise ValueError("Expected one ZIP per platform")
    expected = {f"CryptoFiner-{data['version']}-{p}.zip" for p in PLATFORMS}
    seen = set()
    for asset in assets:
        if not isinstance(asset, dict) or asset.get("name") not in expected:
            raise ValueError("Unexpected asset name")
        if asset["name"] in seen:
            raise ValueError("Duplicate asset")
        seen.add(asset["name"])
        if not isinstance(asset.get("sha256"), str) or not re.fullmatch(r"[0-9a-fA-F]{64}", asset["sha256"]):
            raise ValueError("Invalid SHA-256")
        if type(asset.get("size")) is not int or asset["size"] <= 0:
            raise ValueError("Invalid asset size")
    return data


def release_copy(body, version):
    """Use the first changelog subheading once, as the GitHub subtitle."""
    heading, _, notes = body.partition("\n")
    subtitle = heading.removeprefix("### ").strip()
    notes = notes.strip()
    if (not heading.startswith("### ") or not subtitle or not notes
            or subtitle.startswith(("#", "CryptoFiner " + version, version))
            or re.search(r"^#\s+", notes, re.M)):
        raise ValueError("Start the entry with ### <release subtitle> followed by notes without an H1")
    return f"CryptoFiner {version} — {subtitle}", notes


def entry(text, version):
    headings = list(re.finditer(r"^## .*$", text, re.M))
    matches = [h for h in headings if re.match(r"## " + re.escape(version) + r"(?=\s|$)", h.group())]
    if len(matches) != 1:
        raise ValueError(f"Expected one changelog entry for {version}")
    h = matches[0]
    end = next((other.start() for other in headings if other.start() > h.start()), len(text))
    body = text[h.end():end].strip()
    # Rendered entries begin with generated release links.
    body = re.sub(r"^\[Release\]\([^\n]*\n\s*", "", body)
    return h.start(), end, body


def replace_section(text, heading, content):
    pattern = r"^## " + re.escape(heading) + r"[ \t]*\n"
    matches = list(re.finditer(pattern, text, re.M))
    if len(matches) != 1:
        raise ValueError(f"Expected one {heading} section")
    start = matches[0].end()
    end = re.search(r"^## ", text[start:], re.M)
    end = start + end.start() if end else len(text)
    return text[:start] + "\n" + content.strip() + "\n\n" + text[end:]


def legacy_downloads(readme):
    """Read the existing download and checksum tables before the first render."""
    section = readme.split("## Download\n", 1)[1].split("\n## ", 1)[0]
    lines = [line for line in section.splitlines() if line.startswith("|")]
    if len(lines) < 3:
        raise ValueError("Missing download table")
    active = re.findall(r"(Stable|Pre-release) · \[([^\]]+)\]", lines[0])
    releases = {}
    for line in lines:
        m = re.fullmatch(r"\| ([\d.]+)( prerelease)? \| (Windows x64|macOS Apple Silicon) \| `([0-9a-f]{64})` \|", line)
        if m:
            version, pre, label, digest = m.groups()
            platform = next(p for p in PLATFORMS if LABELS[p] == label)
            r = releases.setdefault(version, {"version": version, "channel": "prerelease" if pre else "stable",
                                              "commit": "", "assets": []})
            r["assets"].append({"name": f"CryptoFiner-{version}-{platform}.zip", "sha256": digest})
    if not releases:
        raise ValueError("Unrecognized download table")
    latest = {version for _, version in active}
    sources = dict(re.findall(r"\[(Windows x64|Apple Silicon) source\]\(" + re.escape(REPO) + r"/tree/([0-9a-f]{40})\)", section))
    if sources and len(active) > 1:
        releases[active[-1][1]]["sources"] = sources
    return sorted(releases.values(), key=lambda r: r["version"] in latest)


def download_section(releases):
    by_channel = {r["channel"]: r for r in releases}
    channels = [c for c in ("stable", "prerelease") if c in by_channel]
    header = ["Platform"] + [
        f"{'Stable' if c == 'stable' else 'Pre-release'} · [{by_channel[c]['version']}]"
        f"({REPO}/releases/tag/v{by_channel[c]['version']})" for c in channels]
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join(":---" for _ in header) + " |"]
    for platform in PLATFORMS:
        cells = [f"**{LABELS[platform]}**"]
        for c in channels:
            r = by_channel[c]
            name = f"CryptoFiner-{r['version']}-{platform}.zip"
            cells.append(f"[Download ZIP]({REPO}/releases/download/v{r['version']}/{name})"
                         if any(a["name"] == name for a in r["assets"]) else "—")
        lines.append("| " + " | ".join(cells) + " |")
    lines += ["", "Requires Blender 5.3 or newer. Apple Silicon requires ARM64 Blender. Intel Macs are unsupported. Photoshop integration on macOS remains untested.",
              "", "Install the ZIP in Blender through **Preferences → Add-ons → Install from Disk**. Keep only one CryptoFiner installation enabled."]
    for c in channels:
        r = by_channel[c]
        sources = r.get("sources") or {LABELS[p]: r["commit"] for p in PLATFORMS if r["commit"]}
        if sources:
            links = " · ".join(f"[{p} source]({REPO}/tree/{commit})" for p, commit in sources.items())
            lines += ["", f"**{r['version']} {c} source** · {links}"]
        else:
            lines += ["", f"**{r['version']} {c} source** · [Release tag]({REPO}/tree/v{r['version']})"]
    lines += ["", "<details>", "<summary>Download checksums</summary>", "",
              "| Release | Platform | SHA-256 |", "| --- | --- | --- |"]
    for r in releases:
        for a in r["assets"]:
            p = next(p for p in PLATFORMS if a["name"].endswith(f"-{p}.zip"))
            lines.append(f"| {r['version']} {r['channel']} | {LABELS[p]} | `{a['sha256']}` |")
    for r in releases:
        if r.get("sources") and r is not by_channel.get(r["channel"]):
            links = " · ".join(f"[{p} source]({REPO}/tree/{commit})" for p, commit in r["sources"].items())
            lines += ["", f"**{r['version']} source** · {links}"]
    lines += ["", "</details>", "", "<!-- release-downloads: " + json.dumps(releases, separators=(",", ":")) + " -->"]
    return "\n".join(lines)


def render(readme, changelog, manifest, source, seed_readme=None):
    data = validate(manifest)
    version, channel, commit = (data[k] for k in ("version", "channel", "commit"))
    _, _, body = entry(source, version)
    if not body:
        raise ValueError("Empty release entry")
    if not re.search(r"^## Download\s*$", readme, re.M):
        if seed_readme is None:
            raise ValueError("A download table is required to initialize this README")
        seed = STATE.search(seed_readme)
        releases = json.loads(seed[1]) if seed else legacy_downloads(seed_readme)
        first = re.search(r"^## ", readme, re.M)
        if not first:
            raise ValueError("Missing README sections")
        readme = (readme[:first.start()] + "## Download\n\n" + download_section(releases)
                  + "\n\n## Release highlights\n\n" + readme[first.start():])
    match = STATE.search(readme)
    releases = json.loads(match[1]) if match else legacy_downloads(readme)
    # Keep historical checksums while replacing the same version on promotion or rebuild.
    releases = [r for r in releases if r["version"] != version]
    releases.append(data)
    readme = replace_section(readme, "Download", download_section(releases))
    start, end, _ = entry(changelog, version) if re.search(
        r"^## " + re.escape(version) + r"(?=\s|$)", changelog, re.M) else (None, None, None)
    label = "stable" if channel == "stable" else "pre-release"
    header = f"## {version} - Windows x64 and macOS on Apple Silicon ({label})"
    links = " · ".join(f"[{LABELS[p]}]({REPO}/releases/download/v{version}/CryptoFiner-{version}-{p}.zip)"
                       for p in PLATFORMS)
    details = f"[Release]({REPO}/releases/tag/v{version}) · {links} · [Source]({REPO}/tree/{commit})"
    section = f"{header}\n\n{details}\n\n{body}\n\n"
    if start is None:
        first = re.search(r"^## ", changelog, re.M)
        if not first:
            raise ValueError("Missing changelog history")
        changelog = changelog[:first.start()] + section + changelog[first.start():]
    else:
        changelog = changelog[:start] + section + changelog[end:]
    # Keep earlier highlights and replace the matching version on subsequent renders.
    marker = f"### [{version}]"
    highlights = readme.split("## Release highlights\n", 1)[1].split("\n## ", 1)[0].strip()
    old = re.search(r"^" + re.escape(marker) + r".*?(?=^### |\Z)", highlights, re.M | re.S)
    if old:
        highlights = (highlights[:old.start()] + highlights[old.end():]).strip()
    highlight_body = re.sub(r"^### ", "#### ", body, flags=re.M)
    highlights = f"{marker}({REPO}/releases/tag/v{version}) · {label}\n\n{highlight_body}\n\n{highlights}"
    readme = replace_section(readme, "Release highlights", highlights)
    # Remove checkout-specific historical source links in the legacy documentation table.
    readme = re.sub(r" · \[Windows x64 source\]\([^\n]*?\) · \[Apple Silicon source\]\([^\n]*?\)", "", readme)
    _, copy = release_copy(body, version)
    notes = f"{details}\n\n{copy}\n"
    return readme, changelog, notes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--notes", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    readme, changelog = args.root / "README.md", args.root / "CHANGELOG.md"
    if args.notes.resolve() in (readme.resolve(), changelog.resolve(), args.manifest.resolve()):
        parser.error("Notes must be a separate output file")
    try:
        outputs = render(readme.read_text(encoding="utf-8"), changelog.read_text(encoding="utf-8"),
                         json.loads(args.manifest.read_text(encoding="utf-8")), SOURCE.read_text(encoding="utf-8"),
                         SOURCE.with_name("README.md").read_text(encoding="utf-8"))
        files = (readme, changelog, args.notes)
        if args.check:
            stale = [str(p) for p, value in zip(files, outputs)
                     if not p.exists() or p.read_text(encoding="utf-8") != value]
            if stale:
                parser.exit(1, "Out of date: " + ", ".join(stale) + "\n")
        else:
            for p, value in zip(files, outputs):
                p.write_text(value, encoding="utf-8", newline="\n")
    except (OSError, ValueError, KeyError, IndexError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
