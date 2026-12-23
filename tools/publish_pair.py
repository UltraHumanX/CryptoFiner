"""Dry-run by default. Publish only an explicitly reviewed two-platform plan."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tempfile

if __package__:
    from .handoff import gh, REPO, require_reports
    from .release_pair import git, prepare, ROOT, DOCS, release_docs
else:
    from handoff import gh, REPO, require_reports
    from release_pair import git, prepare, ROOT, DOCS, release_docs


def digest(data):
    return sha256(data).hexdigest()


def docs_at(ref):
    return [subprocess.check_output(["git", "show", f"{ref}:{name}"], cwd=ROOT)
            .decode("utf8").replace("\r\n", "\n") for name in DOCS]


def plan_docs(folder, meta, parents):
    source, log = docs_at(meta["commit"])
    _, _, body = release_docs.entry(log, meta["version"])
    title, _ = release_docs.release_copy(body, meta["version"])
    plan = dict(manifest=meta, parents=parents, docs={}, title=title)
    for branch, parent in parents.items():
        output = release_docs.render(*docs_at(parent), meta, log, source)
        target = folder / branch
        target.mkdir(exist_ok=True)
        for name, value in zip(DOCS, output):
            (target / name).write_bytes(value.encode())
            plan["docs"][branch + "/" + name] = digest(value.encode())
        if output[2] != (folder / "notes.md").read_text(encoding="utf8"):
            raise ValueError("Release notes differ across branches")
    plan["notes"] = digest((folder / "notes.md").read_bytes())
    return plan


def approval(plan):
    return digest(json.dumps(plan, sort_keys=True).encode())


def doc_commit(branch, plan, folder):
    # A private Git index avoids touching either branch or the user's working files.
    parent = plan["parents"][branch]
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / "index"))

        def run(*args, data=None):
            return subprocess.check_output(["git", *args], input=data, cwd=ROOT, env=env).decode().strip()

        run("read-tree", parent)
        for name in DOCS:
            data = (folder / branch / name).read_bytes()
            if digest(data) != plan["docs"][branch + "/" + name]:
                raise ValueError("Documentation changed after approval")
            blob = run("hash-object", "-w", "--stdin", data=data)
            run("update-index", "--add", "--cacheinfo", f"100644,{blob},{name}")
        tree = run("write-tree")
        if tree == run("rev-parse", parent + "^{tree}"):
            return parent
        return run("commit-tree", tree, "-p", parent, "-m",
                   "Document paired CryptoFiner " + plan["manifest"]["version"] + " packages")


def check_release(release, meta, draft, notes, title):
    expected = {a["name"]: (a["size"], "sha256:" + a["sha256"], "uploaded") for a in meta["assets"]}
    assets = release["assets"]
    actual = {a["name"]: (a["size"], a["digest"], a["state"]) for a in assets}
    if (actual != expected or len(assets) != 2 or release["isDraft"] != draft
            or release["name"] != title
            or release["tagName"] != "v" + meta["version"]
            or release["isPrerelease"] != (meta["channel"] == "prerelease")
            or release["body"].replace("\r\n", "\n").strip() != notes.strip()):
        raise ValueError("Release verification failed. Inspect GitHub before proceeding.")


def local_reports(folder, meta):
    hashes = {}
    for asset in meta["assets"]:
        target = asset["name"].removeprefix("CryptoFiner-" + meta["version"] + "-").removesuffix(".zip")
        path = folder / (target + ".txt")
        data = path.read_bytes()
        header, _, proof = data.decode("utf8").partition("\n")
        expected = f"CF native {target} PASS {meta['commit']} {asset['sha256']}"
        if header.rstrip("\r") != expected or not proof.strip() or any(
                line.startswith("CF native ") for line in proof.splitlines()):
            raise ValueError(f"Missing current passing native report for {target}")
        hashes[path.name] = digest(data)
    return hashes


def publish(folder, plan, issue):
    meta = plan["manifest"]
    tag = "v" + meta["version"]
    if issue is None:
        if local_reports(folder, meta) != plan["reports"]:
            raise ValueError("Local reports changed after review")
    else:
        pages = json.loads(gh("api", "--paginate", "--slurp",
                              f"repos/{REPO}/issues/{issue}/comments?per_page=100"))
        require_reports([comment for page in pages for comment in page], meta)
    if git("ls-remote", "origin", "refs/tags/" + tag):
        raise ValueError("Tag already exists. Never replace a published build.")
    releases = json.loads(gh("api", "--paginate", "--slurp", f"repos/{REPO}/releases?per_page=100"))
    if any(r["tag_name"] == tag for page in releases for r in page):
        raise ValueError("Existing draft or release. Inspect it before retrying.")
    refs = [f"{doc_commit(b, plan, folder)}:refs/heads/{b}" for b in plan["parents"]]
    refs.append(meta["commit"] + ":refs/tags/" + tag)
    notes = (folder / "notes.md").read_bytes()
    if digest(notes) != plan["notes"]:
        raise ValueError("Review the changed notes")
    args = ["--prerelease", "--latest=false"] if meta["channel"] == "prerelease" else []
    gh("release", "create", tag, *[str(folder / a["name"]) for a in meta["assets"]],
       "-R", REPO, "--draft", "--target", meta["commit"], "--title", plan["title"],
       "--notes-file", str(folder / "notes.md"), *args)

    def readback(draft):
        record = json.loads(gh("release", "view", tag, "-R", REPO, "--json",
                               "name,assets,body,isDraft,isPrerelease,tagName,url"))
        check_release(record, meta, draft, notes.decode(), plan["title"])
        return record["url"]

    readback(True)
    # No force, no merge. Both docs updates and the lightweight tag advance together.
    subprocess.run(["git", "push", "--atomic", "origin", *refs], cwd=ROOT, check=True)
    git("fetch", "--no-tags", "origin", "main", "develop")
    for branch in plan["parents"]:
        for name, value in zip(DOCS, docs_at("origin/" + branch)):
            if digest(value.encode()) != plan["docs"][branch + "/" + name]:
                raise ValueError(f"Remote documentation changed: {branch}/{name}")
    if git("ls-remote", "origin", "refs/tags/" + tag).split()[0] != meta["commit"]:
        raise ValueError("Tag mismatch")
    gh("release", "edit", tag, "-R", REPO, "--draft=false", *args)
    print(readback(False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--issue", type=int, help="Use trusted GitHub reports instead of local reports")
    parser.add_argument("--approve-plan", help="Explicit approval of both ZIPs, notes, tag and both docs commits")
    args = parser.parse_args()
    folder = args.folder.resolve()
    meta = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
    if prepare(folder, meta["channel"]) != meta:
        raise ValueError("Review the current pair")
    if git("remote", "get-url", "--push", "origin").removesuffix(".git") not in (
            "https://github.com/" + REPO, "git@github.com:" + REPO):
        raise ValueError("Unexpected origin")
    git("fetch", "--no-tags", "origin", "main", "develop")
    parents = {b: git("rev-parse", "origin/" + b) for b in ("main", "develop")}
    branch = "main" if meta["channel"] == "stable" else "develop"
    if parents[branch] != meta["commit"]:
        raise ValueError(f"Test the current origin/{branch} SHA before releasing")
    plan = plan_docs(folder, meta, parents)
    plan["issue"] = args.issue
    if args.issue is None:
        plan["reports"] = local_reports(folder, meta)
    (folder / "plan.json").write_text(json.dumps(plan, indent=2), encoding="utf8")
    print("Release title:", plan["title"])
    print("Review both ZIPs, notes.md, main/ and develop/ before approving", approval(plan))
    if args.approve_plan:
        if args.approve_plan != approval(plan):
            parser.error("Plan changed. Obtain fresh approval.")
        publish(folder, plan, args.issue)


if __name__ == "__main__":
    main()
