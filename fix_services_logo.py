"""
Propverse Services - logo fixer (single command).

Run inside the Flutter project folder (the one that has pubspec.yaml):

    python fix_services_logo.py                      (auto-finds serviceslogo.png)
    python fix_services_logo.py "D:\\path\\serviceslogo.png"

What it does (logo only, Dart code is NOT touched):
  1. assets/serviceslogo.png      -> copied as is
  2. assets/logo_white.png        -> white logo, transparent bg (for black screens)
  3. assets/logo_black.png        -> black logo, transparent bg (for white screens)
     (same files are also put in assets/images/)
  4. assets/icon/services_icon*.png -> clean square app-icon files
  5. pubspec.yaml                 -> assets declared + launcher icon config
  6. flutter pub get + flutter_launcher_icons (app icon on phone / web)
"""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

NO_FLUTTER = "--no-flutter" in sys.argv
ARGS = [a for a in sys.argv[1:] if not a.startswith("--")]


def say(msg):
    print(msg, flush=True)


def die(msg):
    say("ERROR: " + msg)
    sys.exit(1)


# ------------------------------------------------------------------ Pillow
try:
    from PIL import Image
except ImportError:
    say("Pillow install aagudhu (oru thadava mattum)...")
    subprocess.run([sys.executable, "-m", "pip", "install", "pillow", "-q"])
    try:
        from PIL import Image
    except ImportError:
        die("Pillow install aagala. Idha run pannunga:  python -m pip install pillow")

ROOT = Path.cwd()
if not (ROOT / "pubspec.yaml").exists():
    die("pubspec.yaml illa. Flutter project folder-kulla (cd D:\\PROJECTS\\propverse_services) run pannunga.")

# ------------------------------------------------------------ find the logo
candidates = []
if ARGS:
    candidates.append(Path(ARGS[0]))
candidates += [
    ROOT / "assets" / "serviceslogo.png",
    Path(r"D:\PROJECTS\propverse_app\assets\serviceslogo.png"),
    Path.home() / "Downloads" / "serviceslogo.png",
]
SRC = next((p for p in candidates if p.exists()), None)
if SRC is None:
    die("serviceslogo.png kidaikkala. Path kudunga:  python fix_services_logo.py \"D:\\...\\serviceslogo.png\"")
say("Logo source : %s" % SRC)

# -------------------------------------------------------------- make logos
im = Image.open(SRC)
if im.mode in ("RGBA", "LA", "P"):
    im = im.convert("RGBA")
    bg = Image.new("RGB", im.size, (255, 255, 255))
    bg.paste(im, mask=im.split()[3])
    im = bg
L = im.convert("L")

bbox = L.point(lambda v: 255 if v < 100 else 0).getbbox()   # strong dark pixels only
if bbox is None:
    die("Logo-la dark (black) part kidaikkala. Black logo on white background venum.")
x0, y0, x1, y1 = bbox
cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
side = max(x1 - x0, y1 - y0)
half = side // 2 + int(side * 0.05)
box = (int(cx - half), int(cy - half), int(cx + half), int(cy + half))

# black -> opaque, white / plate shadow -> transparent
lut = [max(0, min(255, round((255 - v - 60) * 255 / 170.0))) for v in range(256)]
alpha = L.point(lut).crop(box)


def glyph(color, size):
    g = Image.new("RGBA", alpha.size, color + (0,))
    g.putalpha(alpha)
    return g.resize((size, size), Image.LANCZOS)


black = glyph((10, 10, 10), 512)
white = glyph((255, 255, 255), 512)

assets = ROOT / "assets"
for d in (assets, assets / "images", assets / "icon"):
    d.mkdir(parents=True, exist_ok=True)

dest_logo = assets / "serviceslogo.png"
if SRC.resolve() != dest_logo.resolve():
    shutil.copyfile(SRC, dest_logo)

for d in (assets, assets / "images"):
    black.save(d / "logo_black.png")
    white.save(d / "logo_white.png")

icon = Image.new("RGBA", (1024, 1024), (255, 255, 255, 255))
g = glyph((10, 10, 10), int(1024 * 0.74))
icon.alpha_composite(g, ((1024 - g.size[0]) // 2,) * 2)
icon.convert("RGB").save(assets / "icon" / "services_icon.png")

fg = Image.new("RGBA", (1024, 1024), (0, 0, 0, 0))
g = glyph((10, 10, 10), 512)
fg.alpha_composite(g, (256, 256))
fg.save(assets / "icon" / "services_icon_fg.png")

say("Logo files ready : assets/serviceslogo.png, logo_white.png, logo_black.png, icon/services_icon*.png")

# ------------------------------------------------------------ patch pubspec
PUB = ROOT / "pubspec.yaml"
raw = PUB.read_text(encoding="utf-8")
NL = "\r\n" if "\r\n" in raw else "\n"
lines = raw.replace("\r\n", "\n").split("\n")
shutil.copyfile(PUB, ROOT / "pubspec.yaml.bak_logo")

WANT = ["assets/", "assets/images/", "assets/icon/"]


def top_level_end(ls, start):
    for j in range(start + 1, len(ls)):
        if ls[j] and not ls[j].startswith((" ", "\t", "#")):
            return j
    return len(ls)


fi = next((i for i, l in enumerate(lines) if re.match(r"^flutter:\s*(#.*)?$", l)), None)
if fi is None:
    lines += ["", "flutter:", "  uses-material-design: true", "  assets:"] + ["    - " + w for w in WANT]
else:
    end = top_level_end(lines, fi)
    ai = next((k for k in range(fi + 1, end) if re.match(r"^\s{2}assets:\s*(#.*)?$", lines[k])), None)
    if ai is None:
        at = fi + 1
        for k in range(fi + 1, end):
            if re.match(r"^\s{2}uses-material-design:", lines[k]):
                at = k + 1
                break
        lines[at:at] = ["", "  assets:"] + ["    - " + w for w in WANT]
    else:
        existing, indent, k = set(), "    ", ai + 1
        first = True
        while k < len(lines):
            m = re.match(r"^(\s+)-\s*[\"']?([^\"'#\s]+)[\"']?\s*(#.*)?$", lines[k])
            if m:
                if first:
                    indent, first = m.group(1), False
                existing.add(m.group(2))
                k += 1
            elif lines[k].strip() == "" or lines[k].lstrip().startswith("#"):
                k += 1
            else:
                break
        missing = [w for w in WANT if w not in existing]
        lines[ai + 1:ai + 1] = [indent + "- " + w for w in missing]

text = "\n".join(lines)

# launcher icon config
ICON_CFG = (
    "\n# Run once:  dart run flutter_launcher_icons\n"
    "flutter_launcher_icons:\n"
    "  android: true\n"
    "  ios: true\n"
    "  image_path: \"assets/icon/services_icon.png\"\n"
    "  remove_alpha_ios: true\n"
    "  adaptive_icon_background: \"#FFFFFF\"\n"
    "  adaptive_icon_foreground: \"assets/icon/services_icon_fg.png\"\n"
    "  web:\n"
    "    generate: true\n"
    "    image_path: \"assets/icon/services_icon.png\"\n"
    "    background_color: \"#FFFFFF\"\n"
    "    theme_color: \"#0A0A0A\"\n"
)
m = re.search(r"^flutter_launcher_icons:\s*(#.*)?$", text, re.M)
if m is None:
    text = text.rstrip("\n") + "\n" + ICON_CFG
else:
    head, tail = text[:m.end()], text[m.end():]
    tail = re.sub(r"(adaptive_icon_foreground:\s*)[\"']?[^\"'\n]+[\"']?",
                  r'\1"assets/icon/services_icon_fg.png"', tail)
    tail = re.sub(r"(?<!adaptive_icon_)(\bimage_path:\s*)[\"']?[^\"'\n]+[\"']?",
                  r'\1"assets/icon/services_icon.png"', tail)
    text = head + tail

PUB.write_text(text.replace("\n", NL), encoding="utf-8")
say("pubspec.yaml updated (backup: pubspec.yaml.bak_logo)")

has_dev = re.search(r"^\s+flutter_launcher_icons:\s*\^?[\d.]+", text, re.M) is not None

# ------------------------------------------------------------- flutter steps
if NO_FLUTTER:
    say("(--no-flutter: flutter commands skipped)")
    sys.exit(0)


def run(cmd):
    say("> " + cmd)
    return subprocess.run(cmd, shell=True, cwd=str(ROOT)).returncode == 0


ok = True
if not has_dev:
    ok &= run("flutter pub add --dev flutter_launcher_icons")
ok &= run("flutter pub get")
ok &= run("dart run flutter_launcher_icons")

if ok:
    say("")
    say("DONE. Ippo app-a thirumba run pannunga (full restart):  flutter run -d chrome")
else:
    say("")
    say("Files ready, ana oru flutter command fail aachu. App run aana ok. Phone icon venum na:")
    say("  flutter pub get ; dart run flutter_launcher_icons")