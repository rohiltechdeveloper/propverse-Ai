"""Run from the propverse_services folder:  python remove_timer.py"""
import re
from pathlib import Path

f = Path("lib/screens/drive_tab.dart")
s = f.read_text(encoding="utf-8-sig")
original = s

start = s.index("class _OfferCardState")
head, body = s[:start], s[start:]

# timer field, initState, _tick and dispose
body, a = re.subn(r"\n  late (final )?Timer timer;.*?\n  Widget _tag", "\n  Widget _tag", body, count=1, flags=re.S)
# the countdown circle
body, b = re.subn(r"\n( +)SizedBox\(\n(?:(?!\n\1\S).)*?CircularProgressIndicator\((?:(?!\n\1\S).)*?\n\1\),", "", body, count=1, flags=re.S)

if a != 1 or b != 1:
    raise SystemExit("Nothing changed. Send me lib/screens/drive_tab.dart")

backup = f.with_name("drive_tab.dart.bak4")
if not backup.exists():
    backup.write_text(original, encoding="utf-8")
f.write_text(head + body, encoding="utf-8")
print("Timer removed")