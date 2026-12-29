from pathlib import Path

f = Path("lib/screens/tenant_services_tab.dart")
s = f.read_text(encoding="utf-8-sig").replace("\r\n", "\n")

METHOD = """  // Each booking is tried once per app run; the button stays for a retry.
  static final _tried = <int>{};
  bool _analysing = false;

  Future<void> _autoAnalyse() async {
    if (_analysing) return;
    _analysing = true;
    for (final b in List.of(bookings)) {
      if (!mounted) break;
      if (b.status != 'pending' || flows[b.id]?['tier'] != null || !_tried.add(b.id)) continue;
      setState(() => busy = b.id);
      try {
        final text = [b.title, ...b.issues, b.description ?? ''].where((e) => e.isNotEmpty).join('. ');
        await Api.triage(b.id, text);
      } catch (_) {} // the card keeps its button
      await _load();
    }
    if (mounted) setState(() => busy = null);
    _analysing = false;
  }

"""

load = "  Future<void> _load() async {"
done = "        error = null;\n      });\n"

if "_autoAnalyse" in s:
    raise SystemExit("Already done")
if s.count(load) != 1 or s.count(done) != 1:
    raise SystemExit("Nothing changed. Send me tenant_services_tab.dart")

f.with_name(f.name + ".bak5").write_text(s, encoding="utf-8")
s = s.replace(done, done + "      _autoAnalyse();\n").replace(load, METHOD + load)
f.write_text(s, encoding="utf-8")
print("Auto analyse added")