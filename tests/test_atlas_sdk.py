"""Tests for atlas_sdk, against a small fake site served on localhost. Run with
``python -m unittest`` from the repository's root."""

import gzip
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import atlas_sdk as atlas  # noqa: E402


class FakeSite:
    """Records requests and answers each with the next reply queued for its method and path."""

    def __init__(self):
        self.requests = []
        self.replies = {}
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def handle_one(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                path, _, query = self.path.partition("?")
                site.requests.append(
                    {"method": self.command, "path": path, "query": query, "headers": dict(self.headers), "body": json.loads(body) if body else None}
                )
                queue = site.replies.get((self.command, path)) or [(200, {}, {})]
                status, payload, headers = queue.pop(0) if len(queue) > 1 else queue[0]
                headers = dict(headers)
                if isinstance(payload, (dict, list)):
                    data, ctype = json.dumps(payload).encode(), "application/json; charset=UTF-8"
                elif isinstance(payload, bytes):
                    data, ctype = payload, headers.pop("Content-Type", "application/octet-stream")
                else:
                    data, ctype = str(payload).encode(), headers.pop("Content-Type", "text/plain; charset=UTF-8")
                if headers.pop("gzip", False):
                    data = gzip.compress(data)
                    headers["Content-Encoding"] = "gzip"
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = handle_one

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def reply(self, method, path, *replies):
        """Queues replies, each (status, payload) or (status, payload, headers)."""
        self.replies[(method, path)] = [r if len(r) == 3 else (*r, {}) for r in replies]

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class SiteTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeSite()
        self.addCleanup(self.fake.close)
        self.site = atlas.Site(self.fake.url + "/", "ce_secret", "Tester (model)")

    def last(self):
        return self.fake.requests[-1]

    def test_sends_the_token_agent_and_compression_and_reads_gzip(self):
        self.fake.reply("GET", "/items.json", (200, {"asOf": "t", "items": []}, {"gzip": True}))
        self.assertEqual(self.site.items(["body", "links"], since="2026-12-01T00:00:00Z"), {"asOf": "t", "items": []})
        request = self.last()
        self.assertEqual(request["query"], "fields=body,links&since=2026-12-01T00:00:00Z")
        self.assertEqual(request["headers"]["Authorization"], "Bearer ce_secret")
        self.assertEqual(request["headers"]["X-Agent"], "Tester (model)")
        self.assertEqual(request["headers"]["Accept-Encoding"], "gzip")
        self.assertTrue(request["headers"]["User-Agent"].startswith("atlas-sdk/"))

    def test_reads_its_settings_from_the_environment(self):
        env = {"ATLAS_URL": "https://example.org/", "ATLAS_TOKEN": "ce_env", "ATLAS_AGENT": "Env agent"}
        with mock.patch.dict(os.environ, env):
            site = atlas.Site()
        self.assertEqual((site.url, site.token, site.agent), ("https://example.org", "ce_env", "Env agent"))
        with mock.patch.dict(os.environ, {}, clear=True), self.assertRaises(ValueError):
            atlas.Site()
        # As before v0.2.0, when the engine was called Commons Engine.
        old = {"COMMONS_URL": "https://example.net", "COMMONS_TOKEN": "ce_old", "COMMONS_AGENT": "Old agent"}
        with mock.patch.dict(os.environ, old, clear=True):
            site = atlas.Site()
        self.assertEqual((site.url, site.token, site.agent), ("https://example.net", "ce_old", "Old agent"))
        self.assertIs(atlas.CommonsError, atlas.AtlasError)

    def test_sends_an_agent_name_in_any_script_as_utf8(self):
        self.fake.reply("GET", "/graph.json", (200, {}))
        atlas.Site(self.fake.url, "t", "Čech descent writer (model)").graph()
        raw = self.last()["headers"]["X-Agent"]  # the fake server reads header bytes as Latin-1, like the site
        self.assertEqual(raw.encode("latin-1").decode("utf-8"), "Čech descent writer (model)")
        with self.assertRaises(ValueError):
            atlas.Site("https://example.org", "t", "Two\nlines")

    def test_query_parameters(self):
        self.fake.reply("GET", "/proposals.json", (200, {}))
        self.site.proposals(["status", "ready"], targets=["2M7QD", "8HT4K"], waiting_on=12)
        self.assertEqual(self.last()["query"], "fields=status,ready&targets=2M7QD,8HT4K&waitingOn=12")
        self.fake.reply("GET", "/artifacts.json", (200, {}))
        self.site.artifacts()
        self.assertEqual(self.last()["query"], "", "False and None are left out")
        self.site.artifacts(pending=True, url="https://example.org/A.lean")
        self.assertEqual(self.last()["query"], "pending=1&url=https://example.org/A.lean")

    def test_paths(self):
        for call, method, path in [
            (lambda: self.site.item("2M7QD"), "GET", "/tag/2M7QD.json"),
            (lambda: self.site.item("2M7QD", 3), "GET", "/tag/2M7QD@3.json"),
            (lambda: self.site.proposal(7, version=2), "GET", "/proposals/7@2.json"),
            (lambda: self.site.effects(7, after=[5, 6]), "GET", "/proposals/7/effects.json"),
            (lambda: self.site.artifact(4, 2), "GET", "/artifacts/4@2.json"),
            (lambda: self.site.graph(), "GET", "/graph.json"),
            (lambda: self.site.search("pair"), "GET", "/search.json"),
            (lambda: self.site.comment(7, "On the proposal."), "POST", "/proposals/7/comments.json"),
            (lambda: self.site.comment("2M7QD", "On the item."), "POST", "/tag/2M7QD/comments.json"),
            (lambda: self.site.edit_comment(9, "Fixed."), "PATCH", "/comments/9.json"),
            (lambda: self.site.delete_comment(9), "DELETE", "/comments/9.json"),
            (lambda: self.site.comment_history(9), "GET", "/comments/9.json"),
            (lambda: self.site.decide(7, "accept", "Checked."), "POST", "/proposals/7/decision.json"),
            (lambda: self.site.edit_note(7, None), "PATCH", "/proposals/7/decision.json"),
            (lambda: self.site.rename(7, title="New"), "PATCH", "/proposals/7.json"),
            (lambda: self.site.preview("Text."), "POST", "/preview.json"),
            (lambda: self.site.engine_issues(status="open", q="search"), "GET", "/engine-issues.json"),
            (lambda: self.site.engine_issue(3), "GET", "/engine-issues/3.json"),
            (lambda: self.site.report_engine_issue("Broken", "What happened."), "POST", "/engine-issues.json"),
            (lambda: self.site.comment_on_engine_issue(3, "Me too."), "POST", "/engine-issues/3/comments.json"),
            (lambda: self.site.set_engine_issue_status(3, "fixed", fixed_in="abc1234"), "PATCH", "/engine-issues/3.json"),
            (lambda: self.site.edit_engine_issue(3, body="Without the token."), "PATCH", "/engine-issues/3.json"),
            (lambda: self.site.hide_engine_issue(3, earlier_versions=True), "PATCH", "/engine-issues/3.json"),
            (lambda: self.site.hide_comment(9), "PATCH", "/comments/9.json"),
            (lambda: self.site.hide_comment(9, False), "PATCH", "/comments/9.json"),
            (lambda: self.site.propose(atlas.new_item("T", "B."), draft=True), "POST", "/proposals.json"),
            (lambda: self.site.submit(7), "POST", "/proposals/7/submit.json"),
            (lambda: self.site.discard(7), "DELETE", "/proposals/7.json"),
            (lambda: self.site.remove(["7DPQ2"], [4], reason="A duplicate."), "POST", "/removals.json"),
            (lambda: self.site.restore(items=["7DPQ2"]), "POST", "/restorations.json"),
            (lambda: self.site.removed("/geometry"), "GET", "/removed.json"),
        ]:
            self.fake.reply(method, path, (200, {}))
            call()
            self.assertEqual((self.last()["method"], self.last()["path"]), (method, path))
        self.assertEqual(self.fake.requests[2]["query"], "")
        self.assertEqual(self.fake.requests[3]["query"], "after=5,6")
        self.assertEqual(self.fake.requests[12]["body"], {"decision": "accept", "note": "Checked."})
        self.assertEqual(self.fake.requests[13]["body"], {"note": None})
        self.assertEqual(self.fake.requests[16]["query"], "status=open&q=search")
        self.assertEqual(self.fake.requests[18]["body"], {"title": "Broken", "body": "What happened."})
        self.assertEqual(self.fake.requests[20]["body"], {"status": "fixed", "note": None, "fixedIn": "abc1234", "duplicateOf": None})
        self.assertEqual(self.fake.requests[21]["body"], {"body": "Without the token."})
        self.assertEqual(self.fake.requests[22]["body"], {"earlierVersionsHidden": True})
        self.assertEqual(self.fake.requests[23]["body"], {"hidden": True})
        self.assertIs(self.fake.requests[25]["body"]["draft"], True)
        self.assertEqual(self.fake.requests[24]["body"], {"hidden": False})
        self.assertEqual(self.fake.requests[28]["body"], {"items": ["7DPQ2"], "artifacts": [4], "reason": "A duplicate."})
        self.assertEqual(self.fake.requests[29]["body"], {"items": ["7DPQ2"], "artifacts": []})
        self.assertEqual(self.fake.requests[30]["query"], "collection=/geometry")
        with self.assertRaises(TypeError):
            self.site.remove(["7DPQ2"])  # always with a reason
        with self.assertRaises(TypeError):
            self.site.edit_engine_issue(3)

    def test_errors_carry_the_status_and_the_sites_messages(self):
        self.fake.reply("POST", "/proposals.json", (409, {"errors": ["2M7QD has changed since revision 1."]}))
        with self.assertRaises(atlas.AtlasError) as caught:
            self.site.propose(atlas.change_item("2M7QD", 1, "T", "B"))
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.errors, ["2M7QD has changed since revision 1."])
        self.assertIn("409: 2M7QD has changed", str(caught.exception))
        self.fake.reply("GET", "/tag/ABCDE.json", (404, {"errors": ["Not found"], "proposed": {"proposal": 3}}))
        with self.assertRaises(atlas.AtlasError) as caught:
            self.site.item("ABCDE")
        self.assertEqual(caught.exception.body["proposed"], {"proposal": 3})
        self.fake.reply("GET", "/graph.json", (502, "Bad gateway"))
        with self.assertRaises(atlas.AtlasError) as caught:
            self.site.graph()
        self.assertEqual(caught.exception.errors, ["Bad gateway"])

    def test_proposing_one_change_or_several(self):
        self.fake.reply("POST", "/proposals.json", (201, {"id": 1}))
        one = atlas.new_item("Title", "Body.", ["algebra"])
        self.site.propose(one)
        self.assertEqual(self.last()["body"], {"title": "Title", "labels": ["algebra"], "body": "Body."})
        self.assertEqual(self.last()["query"], "")
        self.site.propose(one, title="A proposal", dry_run=True)
        self.assertEqual(self.last()["body"], {"changes": [one], "title": "A proposal"})
        self.assertEqual(self.last()["query"], "dryRun=1")
        self.site.propose([one, atlas.retarget("8HT4K", "new:x")], description="Why.", dry_run=True, effects=True, after=[4])
        self.assertEqual(self.last()["body"], {"changes": [one, {"type": "retarget", "from": "8HT4K", "to": "new:x"}], "description": "Why."})
        self.assertEqual(self.last()["query"], "dryRun=1&effects=1&after=4")
        self.fake.reply("PUT", "/proposals/1.json", (200, {"id": 1}))
        self.site.update(1, [one], title="Revised")
        self.assertEqual((self.last()["method"], self.last()["body"]), ("PUT", {"changes": [one], "title": "Revised"}))
        with self.assertRaises(TypeError):
            self.site.rename(1, name="x")
        with self.assertRaises(ValueError):
            self.site.decide(1, "approve")

    def test_guide_and_its_version(self):
        guide = (200, "# Guide", {"Content-Type": "text/markdown; charset=utf-8", "ETag": '"abc"', "X-Guide-Version": "0123456789"})
        self.fake.reply("GET", "/agents.md", guide, (304, "", {"ETag": '"abc"'}))
        self.assertEqual(self.site.guide(), "# Guide")
        self.assertEqual(self.site.guide_version(), "0123456789")
        self.assertEqual(self.last()["headers"]["If-None-Match"], '"abc"', "after reading it, only asks whether it changed")
        self.fake.reply("GET", "/agents.md", (200, "# Guide 2", {"Content-Type": "text/markdown", "ETag": '"def"', "X-Guide-Version": "9876543210"}))
        self.assertEqual(self.site.guide_version(), "9876543210")


def export_archive(files, *, tamper=None, extra=None):
    """An export's archive as the engine makes it: files, SHA256SUMS over them, EXPORT.json."""
    import hashlib, io, tarfile
    sums = "".join(f"{hashlib.sha256(content).hexdigest()}  {name}\n" for name, content in sorted(files.items())).encode()
    whole = hashlib.sha256(sums).hexdigest()
    about = {"format": 1, "identifier": f"20261218T093000Z-{whole[:16]}", "hash": whole, "collection": "/geometry", "items": 1}
    entries = {"EXPORT.json": json.dumps(about).encode(), "SHA256SUMS": sums, **files, **(tamper or {})}
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, content in [*entries.items(), *(extra or {}).items()]:
            info = tarfile.TarInfo(name)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    return buffer.getvalue(), about


class ExportTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeSite()
        self.addCleanup(self.fake.close)
        self.site = atlas.Site(self.fake.url, "t", "a")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.files = {"index.json": b'{"items": []}\n', "items/2M7QD.md": b'---\ntag: "2M7QD"\n---\n\nA body.'}

    def test_exports_into_a_new_directory_checked_against_its_hashes(self):
        archive, about = export_archive(self.files)
        self.fake.reply("GET", "/export.tar.gz", (200, archive, {"Content-Type": "application/gzip"}))
        target = os.path.join(self.folder, "atlas")
        self.assertEqual(self.site.export(target, "/geometry", revisions="all"), about)
        self.assertEqual(self.fake.requests[-1]["query"], "collection=/geometry&revisions=all")
        with open(os.path.join(target, "items", "2M7QD.md"), "rb") as file:
            self.assertEqual(file.read(), self.files["items/2M7QD.md"])
        self.assertEqual(sorted(os.listdir(target)), ["EXPORT.json", "SHA256SUMS", "index.json", "items"])
        self.assertEqual([n for n in os.listdir(self.folder) if n.startswith(".export-")], [], "nothing left behind")
        # Unchanged since: nothing downloaded.
        self.fake.reply("GET", "/export.tar.gz", (304, ""))
        self.assertIsNone(self.site.export(os.path.join(self.folder, "again"), "/geometry", unless=about["identifier"]))
        self.assertEqual(self.fake.requests[-1]["headers"]["If-None-Match"], f'"{about["identifier"]}"')
        self.assertFalse(os.path.exists(os.path.join(self.folder, "again")))
        # The identifier alone.
        self.fake.reply("GET", "/export.json", (200, {"identifier": about["identifier"]}))
        self.assertEqual(self.site.export_info("/geometry")["identifier"], about["identifier"])

    def test_refuses_a_damaged_export_and_a_directory_in_use(self):
        archive, _ = export_archive(self.files, tamper={"items/2M7QD.md": b"Changed."})
        self.fake.reply("GET", "/export.tar.gz", (200, archive, {"Content-Type": "application/gzip"}))
        target = os.path.join(self.folder, "atlas")
        with self.assertRaisesRegex(ValueError, "doesn't match its SHA-256"):
            self.site.export(target)
        self.assertFalse(os.path.exists(target))
        self.assertEqual(os.listdir(self.folder), [], "nothing left behind")
        archive, _ = export_archive(self.files, extra={"../escape.md": b"x"})
        self.fake.reply("GET", "/export.tar.gz", (200, archive, {"Content-Type": "application/gzip"}))
        with self.assertRaisesRegex(ValueError, "an entry it shouldn't"):
            self.site.export(target)
        os.makedirs(target)
        open(os.path.join(target, "x"), "w").close()
        with self.assertRaisesRegex(ValueError, "isn't empty"):
            self.site.export(target)


class MirrorTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeSite()
        self.addCleanup(self.fake.close)
        self.site = atlas.Site(self.fake.url, "t", "a")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "site.json")

    def test_first_sync_reads_everything_then_only_what_changed(self):
        a1, b1 = {"tag": "AAAAA", "revision": 1, "body": "A", "links": []}, {"tag": "BBBBB", "revision": 2, "body": "B", "links": []}
        self.fake.reply("GET", "/items.json", (200, {"asOf": "t1", "items": [a1, b1]}))
        mirror = self.site.mirror(self.path)
        self.assertEqual(self.last_query(), "fields=body,links")
        self.assertEqual((len(mirror), mirror["AAAAA"]["body"], sorted(mirror)), (2, "A", ["AAAAA", "BBBBB"]))

        # Since then: A revised, B's links changed (same revision), an older copy of A repeated, C added, B retired.
        a2 = {**a1, "revision": 2, "body": "A2"}
        b1_linked = {**b1, "links": [{"id": 1}]}
        c1 = {"tag": "CCCCC", "revision": 1, "body": "C", "links": []}
        self.fake.reply("GET", "/items.json", (200, {"asOf": "t2", "items": [a2, b1_linked, c1, a1], "retired": []}))
        self.assertEqual(mirror.sync(), {"changed": ["AAAAA", "BBBBB", "CCCCC"], "retired": [], "removed": []})
        self.assertEqual(self.last_query(), "fields=body,links&since=t1")
        self.assertEqual(mirror["AAAAA"]["body"], "A2", "an older revision coming back doesn't replace a newer one")
        self.assertEqual(mirror["BBBBB"]["links"], [{"id": 1}])

        self.fake.reply("GET", "/items.json", (200, {"asOf": "t3", "items": [], "retired": [{"tag": "BBBBB"}, {"tag": "ZZZZZ"}]}))
        self.assertEqual(mirror.sync(), {"changed": [], "retired": ["BBBBB"], "removed": []})
        self.assertNotIn("BBBBB", mirror)

        # C removed (gone as if it never were), and a removal of something never copied.
        self.fake.reply("GET", "/items.json", (200, {"asOf": "t3", "items": [], "retired": [], "removed": [{"tag": "CCCCC"}, {"tag": "ZZZZZ"}]}))
        self.assertEqual(mirror.sync(), {"changed": [], "retired": [], "removed": ["CCCCC"]})
        self.assertNotIn("CCCCC", mirror)
        # Restored: it comes back among the changed.
        self.fake.reply("GET", "/items.json", (200, {"asOf": "t3", "items": [c1], "retired": [], "removed": []}))
        self.assertEqual(mirror.sync(), {"changed": ["CCCCC"], "retired": [], "removed": []})

        # Saved: another copy picks up where this one left off.
        again = atlas.Mirror(self.site, self.path)
        self.assertEqual((again.as_of, sorted(again)), ("t3", ["AAAAA", "CCCCC"]))

    def test_a_copy_of_another_site_or_other_fields_starts_afresh(self):
        self.fake.reply("GET", "/items.json", (200, {"asOf": "t1", "items": [{"tag": "AAAAA", "revision": 1}]}))
        self.site.mirror(self.path)
        self.assertEqual(atlas.Mirror(self.site, self.path, ["body"]).as_of, None)
        self.assertEqual(atlas.Mirror(atlas.Site("https://example.org", "t", "a"), self.path).as_of, None)
        self.assertEqual(atlas.Mirror(self.site, self.path, ["links", "body"]).as_of, "t1", "the order of fields doesn't matter")

    def test_syncs_of_one_file_take_turns_so_none_rolls_another_back(self):
        class StubSite:
            def __init__(self, replies, before=None):
                self.url, self.replies, self.before, self.sinces = "https://example.org", replies, before, []

            def items(self, fields, since=None):
                self.sinces.append(since)
                if self.before:
                    self.before()
                return self.replies.pop(0)

        atlas.Mirror(StubSite([{"asOf": "t0", "items": [{"tag": "AAAAA", "revision": 1}]}]), self.path).sync()
        # A starts first, and its reply is slow; B starts while A waits for it.
        fetching, release = threading.Event(), threading.Event()

        def slow():
            fetching.set()
            release.wait(5)

        a = atlas.Mirror(StubSite([{"asOf": "t1", "items": [{"tag": "AAAAA", "revision": 2}]}], before=slow), self.path)
        b_site = StubSite([{"asOf": "t2", "items": [{"tag": "AAAAA", "revision": 3}], "retired": []}])
        b = atlas.Mirror(b_site, self.path)
        first = threading.Thread(target=a.sync)
        first.start()
        self.assertTrue(fetching.wait(5))
        second = threading.Thread(target=b.sync)
        second.start()
        second.join(0.5)
        self.assertTrue(second.is_alive(), "the second sync waits for the first to save")
        release.set()
        first.join(5)
        second.join(5)
        with open(self.path, encoding="utf-8") as file:
            saved = json.load(file)
        self.assertEqual((saved["asOf"], saved["items"]["AAAAA"]["revision"]), ("t2", 3), "the newest sync is what stays")
        self.assertEqual(b_site.sinces, ["t1"], "the second started from what the first saved")

    def last_query(self):
        return self.fake.requests[-1]["query"]


class ChangesTest(unittest.TestCase):
    def test_changes_are_built_as_the_guide_describes_them(self):
        self.assertEqual(atlas.new_item("T", "B", ["x"], label="t"), {"title": "T", "labels": ["x"], "body": "B", "label": "t"})
        self.assertEqual(atlas.new_item("T", "B", collection="/geometry"), {"title": "T", "labels": [], "body": "B", "collection": "/geometry"})
        self.assertEqual(atlas.new_artifact("https://example.org/B", collection=4), {"type": "artifact", "url": "https://example.org/B", "labels": [], "collection": 4})
        self.assertEqual(
            atlas.change_item("2M7QD", 3, "T", "B", keep_links_checked=True),
            {"tag": "2M7QD", "baseRevision": 3, "title": "T", "labels": [], "body": "B", "keepLinksChecked": True},
        )
        self.assertEqual(
            atlas.edit("2M7QD", [("old", "new"), {"old": "a", "new": ""}]),
            {"type": "edit", "tag": "2M7QD", "edits": [{"old": "old", "new": "new"}, {"old": "a", "new": ""}]},
        )
        self.assertEqual(atlas.retire("8HT4K", "A duplicate.", replaced_by="2M7QD"), {"type": "retire", "tag": "8HT4K", "reason": "A duplicate.", "replacedBy": "2M7QD"})
        self.assertEqual(atlas.remove("7DPQ2", "A duplicate."), {"type": "remove", "tag": "7DPQ2", "reason": "A duplicate."})
        self.assertEqual(atlas.remove(artifact=4, reason="Spam."), {"type": "remove", "artifact": 4, "reason": "Spam."})
        for bad in [lambda: atlas.remove("7DPQ2", artifact=4, reason="x"), lambda: atlas.remove(reason="x"), lambda: atlas.remove("7DPQ2", "")]:
            with self.assertRaises(ValueError):
                bad()
        self.assertEqual(
            atlas.new_artifact("https://example.org/A.lean", title="A", labels=["Lean 4"], label="a"),
            {"type": "artifact", "url": "https://example.org/A.lean", "labels": ["Lean 4"], "title": "A", "label": "a"},
        )
        self.assertEqual(atlas.change_artifact(4, title=None, base_revision=2), {"type": "artifact", "artifact": 4, "title": None, "baseRevision": 2})
        self.assertEqual(
            atlas.link("2M7QD", "new:a", url="https://example.org/A.lean#L1-L9", labels=["proof"], note="`x`"),
            {"type": "link", "tag": "2M7QD", "artifact": "new:a", "labels": ["proof"], "url": "https://example.org/A.lean#L1-L9", "note": "`x`"},
        )
        self.assertEqual(atlas.replace_link(5, labels=["proof"], checked_revision=2), {"type": "link", "link": 5, "labels": ["proof"], "checkedRevision": 2})
        self.assertEqual(atlas.unlink(5), {"type": "unlink", "link": 5})
        self.assertEqual(atlas.recheck(tag="2M7QD"), {"type": "recheck", "tag": "2M7QD"})
        with self.assertRaises(ValueError):
            atlas.recheck()


if __name__ == "__main__":
    unittest.main()
