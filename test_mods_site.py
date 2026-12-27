import base64, hashlib, io, json, shutil, struct, subprocess, tempfile, unittest, zipfile
from pathlib import Path
from unittest import mock
import mods_site as site, package

ANNA, BEN = {"login": "anna", "id": 1}, {"login": "ben", "id": 2}
URL = "https://github.com/user-attachments/files/{}/jump-1.zip"


def dll(extra=b""):
    head = bytearray(400); head[:2] = b"MZ"; struct.pack_into("<I", head, 0x3C, 64); head[64:68] = b"PE\0\0"
    struct.pack_into("<H", head, 88, 0x10B); struct.pack_into("<II", head, 88 + 96 + 112, 8192, 72)
    return bytes(head) + extra


# a grey JPG of 16 x 9
JPG = base64.b64decode("/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwhMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjL/wAARCAAJABADASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwAooooA/9k=")


def pack(version=1, extra=b"", more={}, **info):
    return package.build({"id": "jump", "title": "Jump", "summary": "Jump higher.", "how": "", "version": version, "license": "MIT", "game": {"name": "G", "appid": 5},
                          "loader": {"name": "MelonLoader", "version": "0.7.3.0"}, **info}, {"game/Mods/Jump.dll": dll(extra), "source/Jump.cs": b"class Jump {}", **more})


class GitHub:
    """Just enough of GitHub to answer."""
    def __init__(self): self.issues, self.said, self.files, self.labels = {}, {}, {}, []

    def send(self, number, user, data, url=None):
        url = url or URL.format(number); self.files[url] = data
        self.issues[number] = {"number": number, "state": "open", "user": user, "body": f"[jump]({url})"}; self.said.setdefault(number, []); return self.issues[number]

    def comments(self, number): return self.said[number]
    def download(self, url): return self.files[url]

    def __call__(self, method, path, body=None):
        number = int(path.split("/")[1])
        if path.endswith("/comments"): self.said[number].append({"user": {"login": site.BOT}, "body": body["body"]})
        elif method == "PATCH": self.issues[number].update(body)
        elif method == "DELETE": self.labels.append(path)
        return self.issues[number]

    def last(self, number): return self.said[number][-1]["body"]


class T(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.d = Path(t.name); (self.d / "mods").mkdir()
        (self.d / "index.json").write_text('{"format": 1, "mods": [], "pulled": []}')
        p = mock.patch.object(site, "HERE", self.d); p.start(); self.addCleanup(p.stop); self.api = GitHub(); self.scans = []
        l = mock.patch.object(site, "load", lambda: json.loads((self.d / "index.json").read_text())); l.start(); self.addCleanup(l.stop)

    def check(self, number): site.check(self.api, self.api.issues[number], self.scans.append)
    def approve(self, number): site.approve(self.api, number, "2027-01-02", lambda change, message: change())
    def online(self): return {m["id"]: m["version"] for m in site.load()["mods"]}

    def test_the_whole_way(self):
        data = pack(); self.api.send(1, ANNA, data); self.check(1); self.assertIn("waiting for approval", self.api.last(1)); self.assertEqual(self.online(), {}); self.assertEqual(len(self.scans), 1)
        self.approve(1); m = site.load()["mods"][0]
        self.assertEqual((m["owner"], m["files"], m["sha256"]), ("anna", ["Mods/Jump.dll"], hashlib.sha256(data).hexdigest())); self.assertEqual((self.d / m["file"]).read_bytes(), data); self.assertEqual(self.api.issues[1]["state"], "closed")
        self.api.send(2, ANNA, pack(2)); self.check(2); self.assertIn("update of version 1", self.api.last(2)); self.assertEqual(self.online(), {"jump": 1}); self.approve(2)
        self.assertEqual(self.online(), {"jump": 2}); self.assertEqual([p.name for p in self.d.rglob("*.zip")], ["2.zip"])
        site.pull(self.api, 1, "2027-01-03", lambda change, message: change()); self.assertEqual(self.online(), {}); self.assertEqual(site.load()["pulled"][0]["id"], "jump"); self.assertEqual(list(self.d.rglob("*.zip")), [])
        self.api.send(3, BEN, pack(9)); self.check(3); self.assertIn("is taken", self.api.last(3).replace("&#45;", "-"))

    def send_text(self, number, user, data, size=300):
        t = base64.b64encode(data).decode(); parts = [t[i:i + size] for i in range(0, len(t), size)]; text = [f"<!-- unimod-file {i}/{len(parts)}\n{p}\n-->" for i, p in enumerate(parts, 1)]
        self.api.issues[number] = {"number": number, "state": "open", "user": user, "body": "Hello\n\n" + text[0]}; self.api.said[number] = [{"user": user, "body": x} for x in text[1:]]; return parts

    def test_sent_by_the_app(self):
        data = pack(); self.assertGreater(len(self.send_text(1, ANNA, data)), 2); self.api.said[1].insert(0, {"user": BEN, "body": "<!-- unimod-file 2/3\nAAAA\n-->"})
        self.check(1); self.assertIn("waiting for approval", self.api.last(1)); self.approve(1); self.assertEqual((self.d / "mods/jump/1.zip").read_bytes(), data)
        self.send_text(2, ANNA, pack(2)); del self.api.said[2][0]; self.check(2); self.assertIn("missing", self.api.last(2))
        self.send_text(3, ANNA, pack(2)); self.check(3); self.api.said[3][0]["body"] = self.api.said[3][0]["body"].replace("A", "B"); self.approve(3); self.assertEqual(self.online(), {"jump": 1})

    def test_picture(self):
        files = lambda: sorted(p.name for p in self.d.rglob("*.*") if p.name != "index.json"); now = lambda change, message: change()
        self.send_text(1, ANNA, pack(more={"picture.jpg": JPG})); self.check(1); self.assertIn("Picture: yes", self.api.last(1)); self.approve(1); m = site.load()["mods"][0]
        self.assertEqual((files(), m["picture"], m["files"]), (["1.jpg", "1.zip"], hashlib.sha256(JPG).hexdigest(), ["Mods/Jump.dll"])); self.assertEqual((self.d / "mods/jump/1.jpg").read_bytes(), JPG)
        self.assertEqual((self.d / m["file"]).read_bytes(), pack()); self.assertEqual((m["sha256"], m["size"]), (hashlib.sha256(pack()).hexdigest(), len(pack())))       # the zip is as if there were no picture
        self.send_text(2, ANNA, pack(2)); self.check(2); self.assertIn("Picture: none", self.api.last(2)); self.approve(2); self.assertEqual(files(), ["2.zip"]); self.assertNotIn("picture", site.load()["mods"][0])
        self.send_text(3, ANNA, pack(3, more={"picture.jpg": JPG})); self.check(3); self.approve(3); site.pull(self.api, 3, "d", now); self.assertEqual(files(), [])
        for bad in (b"", b"MZ", JPG + b"hidden", JPG[:40], JPG.replace(bytes([0, 9, 0, 16]), bytes([99, 9, 99, 16]))):
            self.send_text(4, ANNA, pack(4, more={"picture.jpg": bad})); self.check(4); self.assertIn("go online yet", self.api.last(4))

    def test_only_the_author_can_take_a_mod_down(self):
        self.send_text(1, ANNA, pack()); self.check(1); self.approve(1); now = lambda change, message: change()
        ask = lambda n, user: (self.api.issues.update({n: {"number": n, "state": "open", "user": user, "body": "<!-- unimod-remove jump -->"}}), self.api.said.update({n: []}), site.withdraw(self.api, self.api.issues[n], "d", now))
        ask(2, BEN); self.assertEqual(self.online(), {"jump": 1}); self.assertIn("no mod of yours", self.api.last(2)); ask(3, ANNA); self.assertEqual(self.online(), {})
        self.assertTrue(site.load()["pulled"][0]["by_author"]); self.assertIn("taken off", self.api.last(1)); self.assertEqual({self.api.issues[n]["state"] for n in (2, 3)}, {"closed"}); self.assertEqual(list(self.d.rglob("*.zip")), [])

    def test_back_after_a_pull(self):
        self.api.send(1, ANNA, pack(2)); self.check(1); self.approve(1); site.pull(self.api, 1, "d", lambda change, message: change())
        self.api.send(2, ANNA, pack(2)); self.check(2); self.assertIn("taken off the list", self.api.last(2)); self.api.send(3, ANNA, pack(3)); self.check(3); self.approve(3)
        self.assertEqual(self.online(), {"jump": 3}); self.assertEqual(site.load()["pulled"][0]["version"], 2)

    def test_others_and_old_versions(self):
        self.api.send(1, ANNA, pack(3)); self.check(1); self.approve(1)
        self.api.send(2, BEN, pack(4)); self.check(2); self.assertIn("Someone else", self.api.last(2)); self.api.send(3, ANNA, pack(3)); self.check(3); self.assertIn("higher version", self.api.last(3))

    def test_approval_is_for_one_file(self):
        self.api.send(1, ANNA, pack()); self.check(1); self.api.send(1, ANNA, pack(extra=b"evil"), URL.format(77)); self.approve(1)
        self.assertEqual(self.online(), {}); self.assertIn("not the one that was checked", self.api.last(1)); self.assertEqual(len(self.api.labels), 1)
        self.check(1); self.assertEqual(self.api.issues[1]["state"], "closed"); self.approve(1); self.assertEqual(self.online(), {})

    def test_approval_needs_a_check(self):
        self.api.send(1, ANNA, pack()); self.approve(1); self.assertEqual(self.online(), {})
        fake = "<!-- unimod " + json.dumps({"sha256": hashlib.sha256(pack()).hexdigest(), "id": "jump", "version": 1}) + " -->"
        self.api.said[1] = [{"user": ANNA, "body": fake}, {"user": {"login": site.BOT}, "body": "text\n" + fake}]; self.approve(1); self.assertEqual(self.online(), {})

    def test_bad_ones(self):
        self.api.issues[1] = {"number": 1, "state": "open", "user": ANNA, "body": None}; self.api.said[1] = []; self.check(1); self.assertIn("no zip file", self.api.last(1))
        for body in ("https://evil.example/files/1/a.zip", "https://github.com/user-attachments/files/1/a.exe"): self.api.issues[1]["body"] = body; self.check(1); self.assertIn("no zip file", self.api.last(1))
        self.api.issues[1]["body"] = URL.format(1) + " " + URL.format(2); self.check(1); self.assertIn("more than one", self.api.last(1))
        for data in (b"nonsense", pack(extra=rb"C:\Users\anna\x"), pack(title="")): self.api.send(2, ANNA, data); self.check(2); self.assertIn("go online yet", self.api.last(2)); self.approve(2)
        self.assertEqual(self.online(), {})

    def test_text_is_harmless(self):
        nasty = '--> <img src=x> @leo [a](https://evil.example) `x` <!-- unimod {"sha256": "0"} -->'
        self.api.send(1, ANNA, pack(title=nasty[:60], summary=nasty)); self.check(1); first, rest = self.api.last(1).split("\n", 1)
        self.assertEqual(json.loads(site.MARK.match(first)[1])["id"], "jump")
        for bad in ("<img", "@leo", "](http", "https://evil", "<!--"): self.assertNotIn(bad, rest)

    def test_only_the_owner(self):
        event = self.d / "e.json"; event.write_text(json.dumps({"action": "labeled", "issue": {"number": 1}, "sender": ANNA, "repository": {"owner": {"login": "leo"}}, "label": {"name": "approved"}}))
        with mock.patch.dict("os.environ", {"GITHUB_EVENT_PATH": str(event), "GITHUB_REPOSITORY": "a/b", "GITHUB_TOKEN": "x"}), mock.patch.object(site, "approve") as go, self.assertRaises(SystemExit): site.main()
        go.assert_not_called()

    def test_an_error_is_told(self):
        self.api.send(1, ANNA, pack())
        def broken(files): raise RuntimeError("scanner")
        with self.assertRaises(RuntimeError): site.tell(self.api, 1, lambda: site.check(self.api, self.api.issues[1], broken))
        self.assertIn("not the fault of your file", self.api.last(1)); self.approve(1); self.assertEqual(self.online(), {})

    def test_login_only_when_needed_and_never_handed_on(self):
        with mock.patch.dict("os.environ", {"GITHUB_REPOSITORY": "a/b", "GITHUB_TOKEN": "secret"}): api = site.Api()
        asked = []
        def urlopen(ask, timeout):
            asked.append((ask.get_header("Authorization"), ask.unredirected_hdrs.get("Authorization")))
            if len(asked) == 1: raise site.urllib.error.HTTPError("u", 404, "", {}, None)
            return io.BytesIO(b"zip")
        with mock.patch.object(site.urllib.request, "urlopen", urlopen): self.assertEqual(api.download(URL.format(1)), b"zip")
        self.assertEqual(asked[0], (None, None)); self.assertEqual(asked[1][1], "Bearer secret")

    def test_push_after_someone_else(self):
        run = lambda *a, cwd: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd, check=True, capture_output=True)
        up, mine, other = self.d / "up.git", self.d / "mine", self.d / "other"; run("init", "--bare", "-b", "main", str(up), cwd=self.d); run("clone", str(up), str(mine), cwd=self.d)
        (mine / "mods").mkdir(); (mine / "mods/.gitkeep").write_text(""); (mine / "index.json").write_text("a"); run("add", "-A", cwd=mine); run("commit", "-m", "1", cwd=mine); run("push", "origin", "HEAD:main", cwd=mine)
        run("clone", str(up), str(other), cwd=self.d); (other / "index.json").write_text("ab"); run("commit", "-am", "2", cwd=other); run("push", "origin", "HEAD:main", cwd=other)
        with mock.patch.object(site, "HERE", mine), mock.patch.object(site.time, "sleep"): site.push(lambda: (mine / "index.json").write_text((mine / "index.json").read_text() + "c"), "3")
        run("pull", cwd=other); self.assertEqual((other / "index.json").read_text(), "abc")

    @unittest.skipUnless(shutil.which("clamscan"), "needs ClamAV")
    def test_real_scanner(self):
        site.scan(package.read(pack())[0]); test_virus = rb"X5O!P%@AP[4\PZX54(P^)7CC)7}" + b"$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
        with self.assertRaises(package.Bad): site.scan({"a": b"fine", "b": test_virus})


if __name__ == "__main__":
    unittest.main()
