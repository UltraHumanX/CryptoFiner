"""Negative tests for the release coordinator. No network or publication."""
import copy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from zipfile import ZipFile

from tools import catalog, handoff, publish_pair, release_pair


class PairTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.sha = "a" * 40
        self.assets = []
        self.comments = []
        for target, label in catalog.PLATFORMS.items():
            path = self.root / catalog.asset_name("0.8.3", target)
            with ZipFile(path, "w") as z:
                z.writestr("test", target)
            asset = dict(name=path.name, size=path.stat().st_size, sha256=sha256(path.read_bytes()).hexdigest())
            self.assets.append(asset)
            path.with_suffix(".json").write_text(json.dumps(dict(asset, commit=self.sha)))
            self.comments.append(dict(author_association="OWNER",
                                      body=f"CF native {label} PASS {self.sha} {asset['sha256']}\nBlender"))
        self.meta = dict(version="0.8.3", commit=self.sha, channel="prerelease", assets=self.assets)
        (self.root / "blender_manifest.toml").write_text('version = "0.8.3"\n')

    def test_review_branch_guards(self):
        summary = self.root / "summary.txt"
        summary.write_text("Review paired builds", encoding="utf8")
        args = SimpleNamespace(summary=summary, post=False)
        for branch in ("integration", "codex/mac-check", "codex/win-check"):
            with self.subTest(branch=branch), patch.object(handoff, "git", side_effect=[
                    self.sha, branch, "", self.sha, "b"*40, "tools/handoff.py"
            ]), patch("builtins.print") as preview, patch.object(handoff, "gh") as gh:
                handoff.request_review(args)
                preview.assert_called_once()
                gh.assert_not_called()
        for branch, dirty in (("main", ""), ("develop", ""), ("integration-old", ""),
                              ("", ""), ("integration", " M tools/handoff.py")):
            with self.subTest(branch=branch), patch.object(handoff, "git",
                    side_effect=[self.sha, branch, dirty]), self.assertRaisesRegex(ValueError, "clean task"):
                handoff.request_review(args)
        with patch.object(handoff, "git", side_effect=[self.sha, "integration", "", "b"*40]), \
                self.assertRaisesRegex(ValueError, "on origin"):
            handoff.request_review(args)

    def test_missing_zip_or_changed_receipt(self):
        with self.assertRaisesRegex(ValueError, "receipt"):
            release_pair.verify(self.root, "b"*40, self.root)
        path = self.root / self.assets[0]["name"]
        path.write_bytes(b"truncated")
        with self.assertRaisesRegex(ValueError, "receipt"):
            release_pair.verify(self.root, self.sha, self.root)
        path.unlink()
        with self.assertRaisesRegex(ValueError, "exactly"):
            release_pair.verify(self.root, self.sha, self.root)

    def test_receipts_cannot_replace_runtime_checks(self):
        with self.assertRaises((ValueError, KeyError)):
            release_pair.verify(self.root, self.sha, self.root)

    def test_reports_must_be_current(self):
        handoff.require_reports(self.comments, self.meta)
        for change in ("FAIL", "wrong revision", "wrong ZIP", "untrusted"):
            stale = copy.deepcopy(self.comments[-1])
            if change == "untrusted":
                stale["author_association"] = "NONE"
            else:
                term = {"FAIL": "PASS", "wrong revision": self.sha,
                        "wrong ZIP": self.assets[-1]["sha256"]}[change]
                stale["body"] = stale["body"].replace(term, change)
            with self.assertRaises(ValueError):
                handoff.require_reports(self.comments[:1] + [stale], self.meta)
        later = dict(self.comments[0], body=self.comments[0]["body"].replace("PASS", "FAIL"))
        with self.assertRaises(ValueError):
            handoff.require_reports(self.comments + [later], self.meta)

    def test_local_handoff_needs_no_remote(self):
        with patch.object(handoff, "git", side_effect=["clean", self.sha]) as git, \
                patch.object(handoff, "gh") as gh, patch("builtins.print"):
            handoff.inbox()
            self.assertEqual([c.args for c in git.call_args_list],
                             [("status", "-sb"), ("rev-parse", "HEAD")])
            gh.assert_not_called()
        with self.assertRaisesRegex(ValueError, "issue number"):
            handoff.record(SimpleNamespace(post=True, issue=None))

    def test_local_reports_bind_both_devices_to_approval(self):
        with self.assertRaises(FileNotFoundError):
            publish_pair.local_reports(self.root, self.meta)
        for c in self.comments:
            path = self.root / (c["body"].split()[2] + ".txt")
            path.write_text(c["body"], encoding="utf8")
        def fingerprint():
            return publish_pair.approval(dict(manifest=self.meta,
                                              reports=publish_pair.local_reports(self.root, self.meta)))
        original = fingerprint()
        body = self.comments[-1]["body"]
        path.write_text(body + " 5.3", encoding="utf8")
        self.assertNotEqual(original, fingerprint())
        for invalid in (body.replace("PASS", "FAIL"), body.replace(self.sha, "other"),
                        body.replace(self.assets[-1]["sha256"], "other"), body.splitlines()[0],
                        body + "\n" + body.replace("PASS", "FAIL")):
            path.write_text(invalid, encoding="utf8")
            with self.assertRaises(ValueError):
                fingerprint()

    def test_hosted_builds_are_manual_only(self):
        workflow = (handoff.ROOT / ".github/workflows/paired.yml").read_text(encoding="utf8")
        triggers = workflow.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
        self.assertEqual(triggers.strip(), "workflow_dispatch:")

    def test_partial_upload_or_premature_publication(self):
        assets = [dict(name=a["name"], digest="sha256:" + a["sha256"],
                       state="uploaded", size=a["size"]) for a in self.assets]
        title = "CryptoFiner 0.8.3 — Faster GPU Previews on Windows & Mac"
        draft = dict(name=title, tagName="v0.8.3", assets=assets, isDraft=True, isPrerelease=True, body="Reviewed")
        publish_pair.check_release(draft, self.meta, True, "Reviewed", title)
        for change in (dict(name="CryptoFiner 0.8.3"), dict(assets=assets[:1]), dict(isDraft=False), dict(body="Different"),
                       dict(isPrerelease=False), dict(assets=[assets[0], dict(assets[1], digest=None)])):
            with self.assertRaises(ValueError):
                publish_pair.check_release(draft | change, self.meta, True, "Reviewed", title)

    def test_branch_movement_invalidates_approval(self):
        plan = dict(manifest=self.meta, parents={"main": "b"*40, "develop": self.sha})
        changed = copy.deepcopy(plan)
        changed["parents"]["develop"] = "c"*40
        self.assertNotEqual(publish_pair.approval(plan), publish_pair.approval(changed))
