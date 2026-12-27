"""Runs on GitHub: checks mods that were sent in as an issue, and publishes the ones the owner approved.
It reads packages and never runs anything from them. Text from strangers never reaches a shell."""
import base64, binascii, hashlib, json, os, re, subprocess, sys, tempfile, time, urllib.error, urllib.request
from pathlib import Path
import package

HERE = Path(__file__).resolve().parent
FILE = re.compile(r"https://github\.com/user-attachments/files/\d+/[A-Za-z0-9._-]+\.zip")
PART = re.compile(r"<!-- unimod-file (\d{1,2})/(\d{1,2})\r?\n([A-Za-z0-9+/=]+)\r?\n-->")      # how the app sends a small file
REMOVE = re.compile(r"<!-- unimod-remove ([a-z0-9-]{1,60}) -->")
MARK = re.compile(r"<!-- unimod (\{[^\n]*\}) -->\Z")
BOT = "github-actions[bot]"


class Api:
    def __init__(self):
        self.repo, self.token = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"]

    def __call__(self, method, path, body=None):
        r = urllib.request.Request(f"https://api.github.com/repos/{self.repo}/{path}", method=method, data=None if body is None else json.dumps(body).encode(),
                                   headers={"Authorization": "Bearer " + self.token, "Accept": "application/vnd.github+json", "User-Agent": "unimod-mods"})
        with urllib.request.urlopen(r, timeout=60) as f:
            text = f.read()
        return json.loads(text) if text else None

    def comments(self, number):
        found = []
        for page in range(1, 11):
            part = self("GET", f"issues/{number}/comments?per_page=100&page={page}")
            found += part
            if len(part) < 100:
                return found
        raise package.Bad("Too many comments.")

    def download(self, url):
        for login in ({}, {"Authorization": "Bearer " + self.token}):        # the login is only needed while this page is private
            ask = urllib.request.Request(url, headers={"User-Agent": "unimod-mods"})
            for k, v in login.items():
                ask.add_unredirected_header(k, v)                             # never handed on to another address
            try:
                with urllib.request.urlopen(ask, timeout=120) as f:
                    return f.read(package.MAX_ZIP + 1)
            except urllib.error.HTTPError as e:
                if e.code not in (401, 403, 404) or login:
                    raise


def plain(text):
    """Text from a stranger, so that it can't make links, pictures, mentions or HTML."""
    text = re.sub(r"\s+", " ", str(text))
    return "".join(c if c.isalnum() or c in " .,;?'%/" else f"&#{ord(c)};" for c in text)


def attached(body):
    urls = list(dict.fromkeys(FILE.findall(body or "")))
    if len(urls) != 1:
        raise package.Bad("There is no zip file in the text yet. Edit it and drag the file in." if not urls else "There is more than one zip file. Send only one.")
    return urls[0]


def received(api, issue):
    """The file of an issue: dragged in, or sent by the app as text in the issue and its comments."""
    own = [issue["body"] or ""] + [c["body"] or "" for c in api.comments(issue["number"]) if c["user"].get("id") == issue["user"]["id"]]
    parts = [m for text in own for m in PART.findall(text)]
    if not parts:
        return api.download(attached(issue["body"]))
    if FILE.search(own[0]):
        raise package.Bad("There is more than one file. Send only one.")
    count = int(parts[0][1])
    if [(int(i), int(n)) for i, n, _ in parts] != [(i + 1, count) for i in range(count)]:
        raise package.Bad("A part of the file is missing. Please send the mod again.")
    try:
        return base64.b64decode("".join(p[2] for p in parts), validate=True)
    except binascii.Error:
        raise package.Bad("The file arrived damaged. Please send the mod again.") from None


def passed(comments):
    """What the first good check of this issue wrote down. It holds for exactly one file."""
    for c in comments:
        lines = c["body"].splitlines()
        if c["user"]["login"] == BOT and lines and (m := MARK.match(lines[0])):
            return json.loads(m[1])
    return None


def load(folder=HERE):
    return json.loads((folder / "index.json").read_text("utf-8"))


def may_publish(index, info, user):
    """A mod belongs to the account that sent it first."""
    if any(p["id"] == info["id"] and p["owner_id"] != user["id"] for p in index["pulled"]):
        raise package.Bad(f"The id {info['id']} is taken. Give the mod another title.")
    if any(p["id"] == info["id"] and info["version"] <= p["version"] for p in index["pulled"]):
        raise package.Bad("This version was taken off the list. A new try needs a higher version.")
    old = next((m for m in index["mods"] if m["id"] == info["id"]), None)
    if old and old["owner_id"] != user["id"]:
        raise package.Bad(f"Someone else already has a mod with the id {info['id']}. Give yours another title.")
    if old and info["version"] <= old["version"]:
        raise package.Bad(f"Version {old['version']} is already online. An update needs a higher version.")
    return old


def scan(files):
    """ClamAV must have looked at every file and found nothing."""
    with tempfile.TemporaryDirectory() as t:
        for i, data in enumerate(files.values()):
            (Path(t) / f"{i}.bin").write_bytes(data)
        run = subprocess.run(["clamscan", "--recursive", "--infected", "--max-filesize=200M", "--max-scansize=200M", t], capture_output=True, text=True)
    if run.returncode == 1:
        raise package.Bad("The virus scanner found something.")
    if run.returncode or f"Scanned files: {len(files)}" not in run.stdout:
        raise RuntimeError("The virus scanner didn't work: " + (run.stderr or run.stdout)[-300:])


def report(info, files, hints, sha, old, size):
    mod = [p for p in sorted(files) if p.startswith("game/")]
    code = [p for p in sorted(files) if p.startswith("source/")]
    mark = json.dumps({"sha256": sha, "id": info["id"], "version": info["version"]})
    said = plain(info["ai"]) + ", according to the sender (this can be faked)" if info.get("ai") else "nobody"
    lines = [f"<!-- unimod {mark} -->", "## Checks passed, waiting for approval", "",
             f"**{plain(info['title'])}**, version {info['version']}, " + (f"update of version {old['version']}" if old else "new mod"), "",
             f"- Game: {plain(info['game']['name'])} (Steam {info['game']['appid']})", f"- Needs: {info['loader']['name']} {info['loader']['version']}",
             f"- What it does: {plain(info['summary'])}", f"- How to use it: {plain(info['how']) or 'not said'}", f"- License: {plain(info['license'])}",
             f"- Checked by an AI before: {said}", f"- Size: {size / 1e6:.1f} MB, {len(mod)} files for the game, {len(code)} source files",
             "- Picture: " + ("yes. Look at it in the app before you approve this" if package.PICTURE in files else "none"), "",
             "**Look at this first:** this mod " + ", ".join(hints) + ". Many good mods do too, but it should fit the description." if hints else "Nothing unusual was found in the mod files.", "",
             "<details><summary>Files that go into the game</summary>", "", *[f"- {plain(p[5:])}" for p in mod], "", "</details>", "",
             "A virus scan and these checks can't find well hidden harmful code. This is not a promise that the mod is safe.", "",
             f"For the owner: the label `approved` puts exactly this file online, `rejected` turns it down. File: `{sha}`"]
    return "\n".join(lines)


def check(api, issue, scanner=scan):
    """Look at a mod that was sent in, and write down the result."""
    number, before = issue["number"], passed(api.comments(issue["number"]))
    say = lambda text: api("POST", f"issues/{number}/comments", {"body": text})
    try:
        data = received(api, issue)
        sha = hashlib.sha256(data).hexdigest()
        if before:
            if before["sha256"] != sha:
                raise package.Bad("The file was changed after the check.")
            return
        files, info, hints = package.check(data)
        old = may_publish(load(), info, issue["user"])
        scanner(files)
    except package.Bad as e:
        if before:                                   # one issue is one file, so an approval can never slip to another one
            say("The file in this issue was changed after it was checked, so it is closed. Please send the new file as a new issue.")
            api("PATCH", f"issues/{number}", {"state": "closed"})
        else:
            say("## This can't go online yet\n\n" + "\n".join("- " + plain(x) for x in str(e).splitlines()[:30]) + "\n\nYou can edit your text and put in a new file. It is then checked again.")
        return
    say(report(info, files, hints, sha, old, len(data)))


def git(*args):
    return subprocess.run(["git", "-c", "user.name=unimod-mods", "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com", *args], cwd=HERE, check=True, capture_output=True, text=True).stdout


def push(change, message):
    """Change the files and push. When something else was pushed in between, start again from there."""
    for attempt in range(6):
        change()
        git("add", "-A", "index.json", "mods")
        git("commit", "-m", message)
        try:
            return git("push", "origin", "HEAD:main")
        except subprocess.CalledProcessError:
            time.sleep(2 * attempt)
            git("fetch", "origin", "main")
            git("reset", "--hard", "origin/main")
    raise RuntimeError("The list couldn't be saved.")


def store(index):
    index["mods"].sort(key=lambda m: m["id"])
    (HERE / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1) + "\n", "utf-8")


def approve(api, number, today, push=push):
    issue = api("GET", f"issues/{number}")               # as it is now, not as it was when the label was set
    say = lambda text: api("POST", f"issues/{number}/comments", {"body": text})
    fine = passed(api.comments(number))
    try:
        if issue["state"] != "open" or not fine:
            raise package.Bad("This mod has not passed the checks.")
        data = received(api, issue)
        if hashlib.sha256(data).hexdigest() != fine["sha256"]:
            raise package.Bad("The file is not the one that was checked.")
        files, info, hints = package.check(data)
        shown = files.pop(package.PICTURE, None)
        if shown:                                           # it lies next to the zip, so launchers before 1.2.0 can still install the mod
            data = package.build(info, files)
            files, info, hints = package.check(data)

        def change():
            index = load()
            may_publish(index, info, issue["user"])
            index["mods"] = [m for m in index["mods"] if m["id"] != info["id"]]
            for f in (HERE / "mods").glob(f"{info['id']}/*.*"):
                f.unlink()
            path = f"mods/{info['id']}/{info['version']}.zip"
            (HERE / path).parent.mkdir(parents=True, exist_ok=True)
            (HERE / path).write_bytes(data)
            if shown:
                (HERE / path).with_suffix(".jpg").write_bytes(shown)
            keep = ("id", "title", "summary", "how", "version", "license", "game", "loader")
            index["mods"].append({**{k: info[k] for k in keep}, "ai": info.get("ai", ""), "owner": issue["user"]["login"], "owner_id": issue["user"]["id"], "approved": today,
                                  "issue": number, "file": path, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "hints": hints,
                                  "files": [f["path"][5:] for f in info["files"] if f["path"].startswith("game/")],
                                  **({"picture": hashlib.sha256(shown).hexdigest()} if shown else {})})
            store(index)
        push(change, f"Publish {info['id']} {info['version']}")
    except package.Bad as e:
        api("DELETE", f"issues/{number}/labels/approved")
        return say("Not published: " + plain(e))
    say("This mod is online now. Thank you for sharing it.")
    api("PATCH", f"issues/{number}", {"state": "closed", "state_reason": "completed"})


def take_down(now, today, by_author, push):
    def change():
        index = load()
        index["mods"] = [m for m in index["mods"] if m["id"] != now["id"]]
        index["pulled"] = [p for p in index["pulled"] if p["id"] != now["id"]] + [{"id": now["id"], "title": now["title"], "owner_id": now["owner_id"], "version": now["version"], "date": today, "by_author": by_author}]
        for f in (HERE / "mods").glob(f"{now['id']}/*.*"):
            f.unlink()
        store(index)
    push(change, f"{'Remove' if by_author else 'Pull'} {now['id']}")


def withdraw(api, issue, today, push=push):
    """People can take down their own mods, without waiting for the owner of this page."""
    wanted = REMOVE.search(issue["body"] or "")
    now = next((m for m in load()["mods"] if wanted and m["id"] == wanted[1] and m["owner_id"] == issue["user"]["id"]), None)
    if now:
        take_down(now, today, True, push)
        api("POST", f"issues/{now['issue']}/comments", {"body": "This mod was taken off the list."})
    api("POST", f"issues/{issue['number']}/comments", {"body": "Done. The mod is off the list." if now else "There is no mod of yours online with this name."})
    api("PATCH", f"issues/{issue['number']}", {"state": "closed", "state_reason": "completed" if now else "not_planned"})


def pull(api, number, today, push=push):
    """Take the mod of this issue off the list. The app warns everyone who has it."""
    fine = passed(api.comments(number))
    now = next((m for m in load()["mods"] if fine and m["id"] == fine["id"]), None)
    if not now:
        return api("POST", f"issues/{number}/comments", {"body": "There is no mod online that belongs to this issue. Set the label on the issue where the mod was sent in."})

    take_down(now, today, False, push)
    api("POST", f"issues/{number}/comments", {"body": "This mod was taken off the list."})


def reject(api, number):
    api("POST", f"issues/{number}/comments", {"body": "This mod was not accepted."})
    api("PATCH", f"issues/{number}", {"state": "closed", "state_reason": "not_planned"})


def tell(api, number, action):
    """Nobody should wait for an answer that never comes."""
    try:
        action()
    except Exception:
        api("POST", f"issues/{number}/comments", {"body": "Something went wrong on this side, so this could not be finished. It is not the fault of your file. The owner of this page can see the error and start it again."})
        raise


def main():
    event, api, today = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text("utf-8")), Api(), time.strftime("%Y-%m-%d")
    if "inputs" in event:                                # the owner started the check again by hand
        number = int(event["inputs"]["number"])
        return tell(api, number, lambda: check(api, api("GET", f"issues/{number}")))
    number = event["issue"]["number"]
    if event["action"] == "opened" and event["issue"]["title"].startswith("[Remove]"):
        return tell(api, number, lambda: withdraw(api, event["issue"], today))
    if event["action"] != "labeled":
        return tell(api, number, lambda: check(api, event["issue"]))
    if event["sender"]["login"] != event["repository"]["owner"]["login"]:
        raise SystemExit("Only the owner decides.")
    tell(api, number, {"approved": lambda: approve(api, number, today), "pulled": lambda: pull(api, number, today), "rejected": lambda: reject(api, number)}[event["label"]["name"]])


if __name__ == "__main__":
    main()
