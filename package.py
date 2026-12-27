"""What a shared mod looks like, and the check for it. Runs in the app and on GitHub, so it uses only plain Python.
It reads files. It never runs or unpacks anything from a package."""
import hashlib, io, json, re, struct, zipfile
from pathlib import PurePosixPath

MB = 1_000_000
MAX_ZIP, MAX_UNPACKED, MAX_FILES, MAX_SOURCE = 25 * MB, 100 * MB, 400, 400_000
# a shared mod may only put files into the folders that its mod loader reads mods from
LOADERS = {"BepInEx": ("BepInEx/plugins/",), "MelonLoader": ("Mods/", "Plugins/", "UserLibs/")}
GAME_TYPES = {".dll", ".png", ".jpg", ".jpeg", ".wav", ".ogg", ".mp3", ".txt", ".md", ".json", ".xml", ".ini", ".cfg"}
SOURCE_TYPES = {".cs", ".csproj", ".sln", ".props", ".targets", ".md", ".txt", ".json", ".xml"}
PICTURE, MAX_PICTURE, MAX_SIDE = "picture.jpg", 300_000, 1600         # what the Community tab shows. It never goes into a game
TEXT = SOURCE_TYPES | {".ini", ".cfg"}
MAGIC = {".png": (b"\x89PNG",), ".jpg": (b"\xff\xd8",), ".jpeg": (b"\xff\xd8",), ".wav": (b"RIFF",), ".ogg": (b"OggS",),
         ".mp3": (b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")}
# made by the game's makers, by Microsoft, or by the mod loader: everyone gets these from their own game or from the loader
NOT_YOURS = re.compile(r"(assembly-csharp.*|gameassembly|unity(engine|player|\.).*|il2cpp.*|mscorlib|netstandard|system(\..*)?|microsoft\..*"
                       r"|bepinex.*|melonloader.*|0harmony.*|harmonyxinterop|mono\.cecil.*|monomod.*|steam_api.*|steamworks.*|facepunch.*)\.dll", re.I)
RESERVED = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", re.I)
PART = re.compile(r"[A-Za-z0-9_()\[\]+,'& -][A-Za-z0-9_.()\[\]+,'& -]*")      # no dot at the start: hidden files and .claude
LICENCE = re.compile(r"(licen[cs]e|notice|copying|third.?party)[^/]*\.(txt|md)", re.I)
AI_FILES = {"claude.md", "agents.md", "gemini.md"}      # an AI could take these for orders
SECRET = re.compile(rb"gh[pousr]_[A-Za-z0-9]{30}|github_pat_[A-Za-z0-9_]{40}|sk-(?:ant-|proj-)?[A-Za-z0-9_-]{32}|xai-[A-Za-z0-9]{40}|AKIA[A-Z0-9]{16}"
                    rb"|glpat-[A-Za-z0-9_-]{20}|xox[abprs]-[A-Za-z0-9-]{20}|hf_[A-Za-z0-9]{30}|AIza[A-Za-z0-9_-]{35}|[MNO][A-Za-z0-9_-]{23,27}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27,}"
                    rb"|-----BEGIN [A-Z ]*PRIVATE KEY|discord(?:app)?\.com/api/webhooks/\d+|https?://[^\s/:@\"']{1,60}:[^\s/@\"']{3,80}@")
# these are only looked for in text and in DLLs, because pictures and sounds hold every short pattern by chance
EMAIL = re.compile(rb"[A-Za-z0-9._%+-]{2,64}@((?:[A-Za-z0-9-]{1,60}\.){1,4}[A-Za-z]{2,10})(?![A-Za-z0-9])")
NO_EMAIL = re.compile(rb"(users\.noreply\.github\.com|(.+\.)?example\.(com|org|net))", re.I)
STEAM_ID = re.compile(rb"(?<!\d)7656119\d{10}(?!\d)")
LETTER = rb"(?:[\w .()+&'-]|\xc3[\x80-\xbf])"
FOLDER = re.compile(rb"(?<![A-Za-z0-9])[A-Za-z]:(?:\\{1,2}|/(?!/))(?:" + LETTER + rb"{1,60}(?:\\{1,2}|/)){1,12}" + LETTER + rb"{2,60}")
USUAL = re.compile(rb"[a-z]:[\\/]+(program files|windows[\\/]|users[\\/]+(public|default)[\\/]|steam|(.*[\\/])?steamapps[\\/])", re.I)      # the same on every PC
HOME = re.compile(rb"[\\/](?:users|home)[\\/]+([^\\/\x00-\x1f\"'<>|:*?]{1,64})[\\/]", re.I)
# words in a DLL that the reviewer should know about. Harmless mods use some of them too.
HINTS = {"can use the internet": (b"HttpClient", b"WebClient", b"HttpWebRequest", b"UnityWebRequest", b"TcpClient", b"UdpClient", b"System.Net.Sockets"),
         "can start other programs": (b"ProcessStartInfo", b"\0Process\0", b"ShellExecute", b"CreateProcess"),
         "can load more code while running": (b"LoadFrom", b"LoadFile", b"DefineDynamicAssembly", b"VirtualAlloc", b"WriteProcessMemory"),
         "can change the Windows registry": (b"RegistryKey", b"\0Registry\0", b"Microsoft.Win32"),
         "can delete files": (b"DeleteFile", b"\0Delete\0"),
         "calls Windows directly": (b"kernel32", b"user32", b"ntdll")}


class Bad(ValueError):
    """Why this package can't be shared or installed, one reason per line."""


def bad_path(name):
    """Why this path is not allowed, or None."""
    if len(name) > 180 or "\\" in name or name != str(PurePosixPath(name)) or name.startswith("/"):
        return "has an odd path"
    for part in name.split("/"):
        if not PART.fullmatch(part) or part.endswith((".", " ")) or part != part.strip() or RESERVED.fullmatch(part):
            return "has a name that isn't allowed"
        if part.lower() in AI_FILES:
            return "could be read as orders by an AI"
    return None


def wide(data):
    """The same bytes with UTF-16 text made plain, because Windows programs store text both ways."""
    return data[::2] + b"\n" + data[1::2]


def private(data, names=(), words=True, licence=False):
    """Private things in a file: a home folder, one of `names` (this PC's user name and the like), or a key.
    `words`: it is text or a DLL. `licence`: it is a licence of someone else's work, which may name them."""
    found = []
    for text in (data, wide(data)):
        for who in HOME.findall(text):
            if who.lower() not in (b"public", b"default", b"all users"):
                found.append("the folder of a Windows user")
        for n in names:
            if re.search(rb"(?<![a-z0-9])" + re.escape(n.lower().encode()) + rb"(?![a-z0-9])", text.lower()):
                found.append("your name, or the name of your PC")
        if SECRET.search(text):
            found.append("something that looks like a password or key")
        if words:
            if any(not NO_EMAIL.fullmatch(e) for e in EMAIL.findall(text)) and not licence:
                found.append("an e-mail address")
            if STEAM_ID.search(text):
                found.append("the number of a Steam account")
            if any(not USUAL.match(m.group()) for m in FOLDER.finditer(text)):
                found.append("the place of a folder on your PC")
    return list(dict.fromkeys(found))


def without_notes(data):
    """A PNG or JPG without the notes that cameras and paint programs hide in it: place, date, device, name.
    None if it is damaged. Anything else comes back as it is."""
    try:
        if data[:4] == b"\x89PNG":
            out, at = [data[:8]], 8
            while True:
                size, kind = struct.unpack_from(">I4s", data, at)
                if at + size + 12 > len(data):
                    return None
                if kind not in (b"eXIf", b"tEXt", b"zTXt", b"iTXt", b"tIME"):
                    out.append(data[at:at + size + 12])
                at += size + 12
                if kind == b"IEND":
                    return b"".join(out)
        if data[:2] == b"\xff\xd8":
            out, at = [data[:2]], 2
            while data[at + 1] != 0xDA:                 # from there on it is the picture itself
                mark, size = struct.unpack_from(">xBH", data, at)
                if data[at] != 0xFF or size < 2 or at + 2 + size > len(data):
                    return None
                part = data[at:at + 2 + size]
                if mark != 0xFE and not 0xE1 <= mark <= 0xEF or part[4:15] == b"ICC_PROFILE" or mark == 0xEE:
                    out.append(part)                    # 0xE2 with colours and 0xEE are needed to show it right
                at += 2 + size
            end = data.rfind(b"\xff\xd9")
            return None if end < at else b"".join(out) + data[at:end + 2]
    except (struct.error, IndexError):
        return None
    return data


def jpg_size(data):
    """(width, height) of a JPG, or None."""
    try:
        at = 2
        while data[at] == 0xFF and data[at + 1] != 0xDA:
            if 0xC0 <= data[at + 1] <= 0xCF and data[at + 1] not in (0xC4, 0xC8, 0xCC):
                height, width = struct.unpack_from(">HH", data, at + 5)
                return width, height
            at += 2 + struct.unpack_from(">H", data, at + 2)[0]
    except (struct.error, IndexError):
        pass
    return None


def managed(data):
    """True for a normal .NET DLL. Other DLLs can't be looked into, so they aren't allowed."""
    try:
        at = struct.unpack_from("<I", data, 0x3C)[0]
        if data[:2] != b"MZ" or data[at:at + 4] != b"PE\0\0":
            return False
        kind = struct.unpack_from("<H", data, at + 24)[0]
        folders = at + 24 + {0x10B: 96, 0x20B: 112}[kind]
        return struct.unpack_from("<II", data, folders + 14 * 8)[1] > 0
    except (struct.error, KeyError):
        return False


def look(path, data, names=()):
    """What is wrong with one file."""
    kind, name = PurePosixPath(path).suffix.lower(), PurePosixPath(path).name
    wrong = [f"{path} contains {p}." for p in private(data, names, kind in TEXT or kind == ".dll", bool(LICENCE.match(name)))]
    if kind == ".dll":
        if NOT_YOURS.fullmatch(name):
            wrong.append(f"{path} belongs to the game or to the mod loader, so it can't be shared.")
        if not managed(data):
            wrong.append(f"{path} is not a normal .NET mod file.")
    elif data[:2] == b"MZ" or data[:4] == b"PK\x03\x04":
        wrong.append(f"{path} is a program or archive with another name.")
    elif kind in MAGIC and not data.startswith(MAGIC[kind]):
        wrong.append(f"{path} is not what its name says.")
    elif kind in (".png", ".jpg", ".jpeg") and without_notes(data) != data:
        wrong.append(f"{path} is damaged." if without_notes(data) is None else f"{path} has hidden notes in it, for example where or when it was made.")
    elif path == PICTURE and (len(data) > MAX_PICTURE or not (size := jpg_size(data)) or not 0 < min(size) <= max(size) <= MAX_SIDE):
        wrong.append("The picture is too large or damaged.")
    elif kind in TEXT:
        try:
            if "\0" in data.decode("utf-8-sig"):
                raise ValueError
        except ValueError:
            wrong.append(f"{path} is not a plain text file.")
    return wrong


def hints(data):
    both = data + wide(data)
    return [say for say, words in HINTS.items() if any(w in both for w in words)]


def text_ok(value, longest, empty=False):
    return isinstance(value, str) and len(value) <= longest and (empty or value.strip()) and not re.search(r"[\x00-\x08\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069]", value)


def check_info(info):
    """What is wrong with mod.json, apart from its file lists."""
    if not isinstance(info, dict) or info.get("format") != 1:
        return ["mod.json is missing or from another version."]
    wrong = [f"mod.json: {key} is missing or too long." for key, longest in (("title", 60), ("summary", 400), ("license", 60)) if not text_ok(info.get(key), longest)]
    if not text_ok(info.get("how"), 600, empty=True):
        wrong.append("mod.json: how is missing or too long.")
    if not isinstance(info.get("id"), str) or not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,46}[a-z0-9])?", info["id"]):
        wrong.append("mod.json: the id is not valid.")
    if type(info.get("version")) is not int or not 1 <= info["version"] <= 9999:
        wrong.append("mod.json: the version must be a whole number.")
    if info.get("ai", "") not in ("", "Claude", "Grok Build"):          # the maker's own AI. It can be faked, so it proves nothing
        wrong.append("mod.json: ai is not valid.")
    game, loader = info.get("game"), info.get("loader")
    if not isinstance(game, dict) or not text_ok(game.get("name"), 100) or type(game.get("appid")) is not int or not 0 < game["appid"] < 2 ** 32:
        wrong.append("mod.json: the Steam game is missing.")
    if not isinstance(loader, dict) or loader.get("name") not in LOADERS or not isinstance(loader.get("version"), str) or not re.fullmatch(r"\d{1,5}(\.\d{1,5}){1,3}", loader["version"]):
        wrong.append("mod.json: the mod loader is not supported.")
    return wrong


def check_path(path, info):
    """Whether a file may be where it is in the package."""
    if why := bad_path(path):
        return f"{path[:100]!r} {why}."
    if path == PICTURE:
        return None
    top, _, rest = path.partition("/")
    kind = PurePosixPath(path).suffix.lower()
    if top == "game":
        if kind not in GAME_TYPES:
            return f"{path}: files of this kind can't be shared."
        if not rest.startswith(LOADERS[info["loader"]["name"]]):
            return f"{path} is outside the folders for mods."
    elif top == "source":
        if kind not in SOURCE_TYPES:
            return f"{path}: files of this kind can't be in the source."
    else:
        return f"{path} doesn't belong in the package."
    return None


def read(data):
    """Everything in a package: ({path: bytes}, info). Raises Bad if it breaks a rule. `data` is the zip as bytes."""
    if len(data) > MAX_ZIP:
        raise Bad("The package is larger than 25 MB.")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            entries = z.infolist()
            if len(entries) > MAX_FILES:
                raise Bad(f"More than {MAX_FILES} files.")
            plain = sum(76 + 2 * len(e.filename.encode()) + e.compress_size for e in entries) + 22
            if z.comment or any(e.comment or e.extra for e in entries) or plain != len(data):
                raise Bad("The package has hidden things in it that belong to no file.")
            files, total = {}, 0
            for e in entries:
                if e.is_dir() or e.flag_bits & 1 or e.external_attr >> 28 not in (0, 8) or e.compress_type not in (0, 8):
                    raise Bad("The package has folders, links or locked files in it.")
                if e.filename.lower() in (n.lower() for n in files):
                    raise Bad(f"{e.filename[:100]!r} is in the package twice.")
                with z.open(e) as f:                 # what the zip says about its size may be a lie
                    files[e.filename] = f.read(MAX_UNPACKED - total + 1)
                total += len(files[e.filename])
                if total > MAX_UNPACKED:
                    raise Bad("The package is larger than 100 MB when unpacked.")
    except (zipfile.BadZipFile, EOFError, OSError, RuntimeError, NotImplementedError, UnicodeError, zipfile.zlib.error) as e:
        raise Bad("This is not a working zip file.") from e
    try:
        info = json.loads(files.pop("mod.json").decode("utf-8"))
    except (KeyError, ValueError, RecursionError):
        raise Bad("mod.json is missing or damaged.") from None
    if wrong := check_info(info):
        raise Bad("\n".join(wrong))
    listed = info.get("files")
    if not isinstance(listed, list) or not all(isinstance(f, dict) and isinstance(f.get("path"), str) for f in listed) or \
            sorted((f["path"], f.get("size"), f.get("sha256")) for f in listed if isinstance(f.get("size"), int) and isinstance(f.get("sha256"), str)) != \
            sorted((p, len(d), hashlib.sha256(d).hexdigest()) for p, d in files.items()):
        raise Bad("The list in mod.json doesn't match the files.")
    wrong = [w for p in files if (w := check_path(p, info))]
    if not any(p.startswith("game/") for p in files):
        wrong.append("There is no mod in the package.")
    if any(p.startswith("game/") and p.lower().endswith(".dll") for p in files) and not any(p.startswith("source/") and p.endswith(".cs") for p in files):
        wrong.append("The source code is missing.")
    if sum(len(d) for p, d in files.items() if p.startswith("source/")) > MAX_SOURCE:
        wrong.append("The source code is too large to be checked.")
    if wrong:
        raise Bad("\n".join(wrong))
    return files, info


def check(data, names=()):
    """Look at a whole package. Returns (files, info, hints). Raises Bad with every reason."""
    files, info = read(data)
    wrong = [w for p, d in files.items() for w in look(p, d, names)] + \
            [f"mod.json contains {p}." for p in private(json.dumps(info, ensure_ascii=False).encode(), names)]
    if wrong:
        raise Bad("\n".join(dict.fromkeys(wrong)))
    said = dict.fromkeys(h for p, d in files.items() if p.lower().endswith(".dll") for h in hints(d))
    return files, info, list(said)


def build(info, files):
    """Make the zip. The same content always gives the same file."""
    info = {**info, "format": 1, "files": [{"path": p, "size": len(d), "sha256": hashlib.sha256(d).hexdigest()} for p, d in sorted(files.items())]}
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for path, data in [("mod.json", json.dumps(info, ensure_ascii=False, indent=1).encode())] + sorted(files.items()):
            entry = zipfile.ZipInfo(path, (2026, 1, 1, 0, 0, 0))
            entry.compress_type, entry.external_attr, entry.create_system = zipfile.ZIP_DEFLATED, 0, 0
            z.writestr(entry, data)
    return out.getvalue()
