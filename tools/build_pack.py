#!/usr/bin/env python3
"""Build one server resource pack out of several, for server.properties to send.

The 26.2 server cannot run Nexo 1.22.1, and Nexo was what merged the server's packs
(the DozyGens GUI/scoreboard pack and the music pack) and sent them to players. This
does that merge instead:

    python3 tools/build_pack.py resourcepack music-pack.zip \
        --out build/DozyGens-Server-Pack.zip

Packs are zips or unpacked folders, listed lowest priority first: when two packs
contain the same file, the later one wins, except font, sounds, lang and atlas files,
which are merged. pack.mcmeta comes from the last pack that has one. The script prints
the SHA-1 for server.properties and writes a glyph table (<out>.glyphs.md) mapping
each custom character to its image; --nexo-glyphs names those rows after the glyph
configs in plugins/Nexo/glyphs.
"""

import argparse
import hashlib
import io
import json
import re
import sys
import zipfile
from pathlib import Path, PurePosixPath

# Files the two packs may both define, merged instead of one replacing the other.
FONT_RE = re.compile(r"^assets/[^/]+/font/[^/]+\.json$")
SOUNDS_RE = re.compile(r"^assets/[^/]+/sounds\.json$")
LANG_RE = re.compile(r"^assets/[^/]+/lang/[^/]+\.json$")
ATLAS_RE = re.compile(r"^assets/[^/]+/atlases/[^/]+\.json$")

# The DozyGens pack swaps the vanilla diamond texture as a "is the pack loading?" test.
# Fine on a test client, wrong on a live server, so it is left out unless asked for.
LOAD_TEST_FILES = {"assets/minecraft/textures/item/diamond.png"}


def read_pack(path):
    """Return {posix path: bytes} for a pack zip or an unpacked pack folder."""
    path = Path(path)
    files = {}
    if path.is_dir():
        for f in path.rglob("*"):
            if f.is_file():
                files[f.relative_to(path).as_posix()] = f.read_bytes()
    else:
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                if not info.is_dir():
                    files[info.filename] = z.read(info)
    # A zip made by right-clicking a folder nests everything one level down.
    if "pack.mcmeta" not in files:
        tops = {p.split("/", 1)[0] for p in files}
        if len(tops) == 1:
            top = tops.pop() + "/"
            files = {p[len(top):]: b for p, b in files.items() if p.startswith(top)}
    return files


def load_json(data, name):
    try:
        return json.loads(data.decode("utf-8-sig"))
    except ValueError as e:
        sys.exit(f"error: {name} is not valid JSON ({e})")


def merge_json(path, base, extra, warnings):
    """Merge two copies of a mergeable JSON file; the second one wins on real clashes."""
    a, b = load_json(base, path), load_json(extra, path)
    if FONT_RE.match(path) or ATLAS_RE.match(path):
        key = "providers" if FONT_RE.match(path) else "sources"
        merged, seen = [], set()
        for entry in a.get(key, []) + b.get(key, []):
            sig = json.dumps(entry, sort_keys=True)
            if sig not in seen:
                seen.add(sig)
                merged.append(entry)
        if FONT_RE.match(path):
            claimed = {}
            for p in merged:
                for row in p.get("chars", []):
                    for ch in row:
                        if ch == "\u0000":
                            continue
                        if ch in claimed and claimed[ch] != p.get("file"):
                            warnings.append(
                                f"{path}: U+{ord(ch):04X} is drawn by both {claimed[ch]} and "
                                f"{p.get('file')}; the first one listed wins in game")
                        claimed.setdefault(ch, p.get("file"))
        return {**a, **b, key: merged}
    # sounds.json and lang files are flat maps of name -> definition.
    for k in a.keys() & b.keys():
        if a[k] != b[k]:
            warnings.append(f"{path}: '{k}' is defined by both packs; using the DozyGens one")
    return {**a, **b}


def resolve(ns_path, folder, ext):
    """'ns:some/path' (or 'some/path') -> assets/ns/<folder>/some/path<ext>."""
    ns, _, rel = ns_path.rpartition(":")
    ns = ns or "minecraft"
    if ext and rel.endswith(ext):
        rel = rel[: -len(ext)]
    return f"assets/{ns}/{folder}/{rel}{ext}"


def validate(files):
    """Report references that point at files the pack does not contain."""
    problems = []
    for path, data in files.items():
        if FONT_RE.match(path):
            for p in load_json(data, path).get("providers", []):
                if p.get("type") == "bitmap" and "file" in p:
                    target = resolve(p["file"], "textures", "")
                    if target not in files:
                        problems.append(f"{path}: glyph image {p['file']} not found (expected {target})")
        elif SOUNDS_RE.match(path):
            ns = path.split("/")[1]
            for event, spec in load_json(data, path).items():
                for s in spec.get("sounds", []):
                    name = s["name"] if isinstance(s, dict) else s
                    if isinstance(s, dict) and s.get("type") == "event":
                        continue
                    target = resolve(name if ":" in name else f"{ns}:{name}", "sounds", ".ogg")
                    if target not in files:
                        problems.append(f"{path}: sound '{event}' needs {target}, which is missing")
    return problems


def fix_misplaced_font_images(files, log):
    """Font bitmaps resolve under textures/. Move any that sit next to the font JSON,
    and drop leftovers there once the real one exists - the game never reads them."""
    for path, data in list(files.items()):
        if not FONT_RE.match(path):
            continue
        for p in load_json(data, path).get("providers", []):
            if p.get("type") != "bitmap" or "file" not in p:
                continue
            want = resolve(p["file"], "textures", "")
            ns, _, rel = p["file"].rpartition(":")
            stray = f"assets/{ns or 'minecraft'}/{rel}"
            if stray not in files:
                continue
            if want in files:
                del files[stray]
                log.append(f"removed {stray} (unused; the font reads {want})")
            else:
                files[want] = files.pop(stray)
                log.append(f"moved {stray} -> {want} (font images live under textures/)")


def glyph_table(files, glyph_dir):
    """Map each bitmap glyph to its character, named after the Nexo glyph config if given."""
    names = {}
    if glyph_dir:
        try:
            import yaml
        except ImportError:
            yaml = None
        for yml in sorted(Path(glyph_dir).rglob("*.yml")):
            text = yml.read_text(encoding="utf-8")
            data = yaml.safe_load(text) if yaml else None
            if not isinstance(data, dict):
                continue
            for name, spec in data.items():
                if isinstance(spec, dict) and spec.get("texture"):
                    tex = str(spec["texture"]).removesuffix(".png")
                    names.setdefault(tex.split(":")[-1], name)
    rows = []
    for path in sorted(files):
        if not FONT_RE.match(path):
            continue
        font_ns = path.split("/")[1]
        font_id = f"{font_ns}:{PurePosixPath(path).stem}"
        for p in load_json(files[path], path).get("providers", []):
            if p.get("type") != "bitmap":
                continue
            tex = p.get("file", "").removesuffix(".png")
            name = names.get(tex.split(":")[-1], "")
            for row in p.get("chars", []):
                for ch in row:
                    if ch != "\u0000":
                        rows.append((name, font_id, ch, tex))
    return rows


def write_zip(files, out):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for path in sorted(files):
            info = zipfile.ZipInfo(path, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            # .ogg and .png are already compressed; storing them keeps the zip fast to build.
            if path.endswith((".ogg", ".png")):
                info.compress_type = zipfile.ZIP_STORED
            z.writestr(info, files[path])
    data = buf.getvalue()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    return data


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("packs", nargs="+", help="pack zips or folders, lowest priority first")
    ap.add_argument("--nexo-glyphs", help="plugins/Nexo/glyphs, used to name the glyph table")
    ap.add_argument("--out", default="build/DozyGens-Server-Pack.zip")
    ap.add_argument("--keep-load-test", action="store_true",
                    help="keep the DozyGens diamond texture swap (off for a live server)")
    args = ap.parse_args()

    warnings, log = [], []
    files, meta = {}, None
    for source in args.packs:
        pack = read_pack(source)
        if not args.keep_load_test:
            for f in LOAD_TEST_FILES:
                pack.pop(f, None)
        if "pack.mcmeta" in pack:
            this_meta = load_json(pack.pop("pack.mcmeta"), f"{source} pack.mcmeta")
            # Keep overlays from earlier packs so their version-specific folders still apply.
            if meta and "overlays" in meta and "overlays" not in this_meta:
                this_meta["overlays"] = meta["overlays"]
            meta = this_meta
        for path, data in pack.items():
            if path in files and (FONT_RE.match(path) or SOUNDS_RE.match(path)
                                  or LANG_RE.match(path) or ATLAS_RE.match(path)):
                merged = merge_json(path, files[path], data, warnings)
                files[path] = json.dumps(merged, indent=2, ensure_ascii=False).encode("utf-8")
            else:
                if path in files and files[path] != data and path != "pack.png":
                    warnings.append(f"{path} is in more than one pack; using the one from {source}")
                files[path] = data
    if meta is None:
        sys.exit("error: none of the packs has a pack.mcmeta; the game will not load the result")
    files["pack.mcmeta"] = json.dumps(meta, indent=2, ensure_ascii=False).encode("utf-8")

    fix_misplaced_font_images(files, log)
    files.pop("README.txt", None)

    out = Path(args.out)
    data = write_zip(files, out)
    sha1 = hashlib.sha1(data).hexdigest()

    rows = glyph_table(files, args.nexo_glyphs)
    table = out.with_suffix(".glyphs.md")
    lines = ["| Glyph | Font | Character | Codepoint | Texture |", "|---|---|---|---|---|"]
    for name, font, ch, tex in rows:
        lines.append(f"| {name or '-'} | {font} | {ch} | U+{ord(ch):04X} | {tex} |")
    table.write_text("\n".join(lines) + "\n", encoding="utf-8")

    for line in log:
        print(f"fixed: {line}")
    for w in warnings:
        print(f"warning: {w}")
    problems = validate(files)
    for p in problems:
        print(f"MISSING: {p}")
    sounds = sum(1 for p in files if p.endswith(".ogg"))
    print(f"\nwrote {out} ({len(data) / 1_048_576:.1f} MB, {len(files)} files, {sounds} sounds, {len(rows)} glyphs)")
    print(f"glyph table: {table}")
    print(f"\nserver.properties:\n  resource-pack=<direct download link to {out.name}>\n  resource-pack-sha1={sha1}")
    if len(data) > 250 * 1_048_576:
        print("warning: over 250 MB - clients will refuse to download it")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
