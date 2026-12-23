"""Review requests and native Blender test reports for CryptoFiner."""
import argparse
import json
from pathlib import Path
import platform
import subprocess
import sys

if __package__:
    from .release_pair import git, prepare, ROOT
else:
    from release_pair import git, prepare, ROOT

REPO = "UltraHumanX/CryptoFiner"


def gh(*args):
    return subprocess.check_output(["gh", *args], cwd=ROOT, encoding="utf8").strip()


def inbox(github=False):
    print("Local", git("status", "-sb"))
    print("Candidate", git("rev-parse", "HEAD"))
    if not github:
        return
    print("Remote develop", git("ls-remote", "origin", "refs/heads/develop"))
    for kind in ("pr", "issue"):
        print(kind, gh(kind, "list", "-R", REPO, "--state", "open", "--limit", "30"))
    print(gh("run", "list", "-R", REPO, "--limit", "10", "--json",
             "databaseId,headBranch,headSha,conclusion,status,workflowName",
             "--jq", '.[] | [.databaseId,.workflowName,.headBranch,.headSha,(.conclusion // .status)] | @tsv'))


def request_review(args):
    sha = git("rev-parse", "HEAD")
    branch = git("branch", "--show-current")
    if branch != "integration" and not branch.startswith("codex/"):
        raise ValueError("Use a clean task branch (integration or codex/*)")
    if git("status", "--porcelain", "--untracked-files=no"):
        raise ValueError("Use a clean task branch")
    remote = git("ls-remote", "origin", "refs/heads/" + branch).split()
    if not remote or remote[0] != sha:
        raise ValueError("The approved task branch must already be on origin")
    base = git("ls-remote", "origin", "refs/heads/develop").split()[0]
    files = git("diff", "--name-only", base + "..." + sha)
    if not files:
        raise ValueError("No changes relative to develop")
    summary = args.summary.read_text(encoding="utf8").strip()
    if not summary:
        raise ValueError("Supply review context")
    body = (f"{summary}\n\nBase `{base}` · Candidate `{sha}`\n\n"
            f"### Changed files\n\n```text\n{files}\n```\n\n"
            "### Native review\n\n- [ ] Windows x64 · Vulkan\n"
            "- [ ] Apple Silicon · Metal\n- [ ] Shared code and release notes reviewed\n\n"
            "Use PLATFORMS.md. Record exact SHA and ZIP checksums. Do not publish from this PR.")
    print(body)
    if args.post:
        print(gh("pr", "create", "-R", REPO, "--draft", "--base", "develop", "--head", branch,
                 "--title", args.title, "--body", body))


def record(args):
    if args.post and args.issue is None:
        raise ValueError("Posting requires an issue number")
    meta = json.loads((args.folder / "manifest.json").read_text(encoding="utf8"))
    if prepare(args.folder, meta["channel"]) != meta:
        raise ValueError("Stale manifest")
    target = {("win32", "amd64"): "Windows-x64", ("darwin", "arm64"): "macOS-arm64"}[
        (sys.platform, platform.machine().lower())]
    asset, = [a for a in meta["assets"] if a["name"].endswith(target + ".zip")]
    proof = args.results.read_text(encoding="utf8").strip()
    if not proof:
        raise ValueError("Describe the actual Blender checks and limitations")
    header = f"CF native {target} {args.result} {meta['commit']} {asset['sha256']}"
    body = f"{header}\n\n{asset['name']} · {platform.platform()}\n\n{proof}"
    print(body)
    if args.post:
        print(gh("issue", "comment", str(args.issue), "-R", REPO, "--body", body))


def require_reports(comments, meta):
    for asset in meta["assets"]:
        platform_name = asset["name"][len("CryptoFiner-" + meta["version"] + "-"):-4]
        prefix = f"CF native {platform_name} "
        reports = [c["body"].splitlines()[0] for c in comments
                   if c["author_association"] in ("OWNER", "MEMBER", "COLLABORATOR")
                   and c["body"].startswith(prefix)]
        if not reports or reports[-1] != f"{prefix}PASS {meta['commit']} {asset['sha256']}":
            raise ValueError(f"Missing current passing native report for {platform_name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action")
    sub.add_parser("github", help="Read the optional GitHub inbox")
    review = sub.add_parser("request")
    review.add_argument("title")
    review.add_argument("summary", type=Path)
    review.add_argument("--post", action="store_true", help="Open the draft PR after authorization")
    view = sub.add_parser("show")
    view.add_argument("issue", type=int)
    report = sub.add_parser("report")
    report.add_argument("issue", type=int, nargs="?")
    report.add_argument("folder", type=Path)
    report.add_argument("result", choices=["PASS", "FAIL"])
    report.add_argument("results", type=Path, help="Reviewed plain text, no private paths, logs or images")
    report.add_argument("--post", action="store_true", help="Send only after authorization")
    args = parser.parse_args()
    if args.action == "request":
        request_review(args)
    elif args.action == "report":
        record(args)
    elif args.action == "show":
        print(gh("api", f"repos/{REPO}/issues/{args.issue}", "--jq", "[.title,.body][]"))
        print(gh("api", "--paginate", f"repos/{REPO}/issues/{args.issue}/comments?per_page=100",
                 "--jq", '.[] | [.created_at,.user.login,.body][]'))
    else:
        inbox(github=args.action == "github")


if __name__ == "__main__":
    main()
