import 'dart:async';

import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

import '../core/api.dart';
import '../header.dart';
import '../theme.dart';
import 'post_property_screen.dart';

Future<(List, List<Map>)> loadData() async {
  final all = await Api.get('/v1/user-listings') as List;
  final mine = all.where((p) => p['is_mine'] == true).toList();
  final leads = <Map>[];
  await Future.wait(mine.map((p) async {
    final rows = await Api.get('/v1/user-listings/${p['id']}/interests') as List;
    leads.addAll(rows.map((r) => {...r as Map, 'property': p['title']}));
  }));
  return (mine, leads);
}

class Dashboard extends StatefulWidget {
  const Dashboard({super.key, required this.leadsOnly, required this.go});
  final bool leadsOnly;
  final ValueChanged<int> go;
  @override
  State<Dashboard> createState() => _DashboardState();
}

class _DashboardState extends State<Dashboard> {
  late Future<(List, List<Map>)> data = loadData();
  Timer? _timer;

  @override
  void initState() {
    super.initState();
    // New messages appear without pulling to refresh.
    _timer = Timer.periodic(const Duration(seconds: 20), (_) async {
      try {
        final next = await loadData();
        if (mounted) {
          setState(() {
            data = Future.value(next);
          });
        }
      } catch (_) {} // keep what is on screen
    });
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  Future<void> _refresh() async {
    final next = loadData();
    setState(() {
      data = next;
    });
    await next;
  }

  Widget _stat(String value, String label, int tab) => Expanded(
        child: Card(
          child: InkWell(
            onTap: () => widget.go(tab),
            child: Padding(
              padding: const EdgeInsets.all(20),
              child: Column(children: [
                Text(value, style: const TextStyle(fontSize: 30, fontWeight: FontWeight.w800)),
                Text(label, style: const TextStyle(color: AppColors.grey)),
              ]),
            ),
          ),
        ),
      );

  Widget _action(IconData icon, String title, String hint, VoidCallback onTap) => Card(
        margin: const EdgeInsets.only(top: 12),
        child: ListTile(
          contentPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 6),
          leading: CircleAvatar(
              backgroundColor: AppColors.black, child: Icon(icon, color: AppColors.white)),
          title: Text(title, style: const TextStyle(fontWeight: FontWeight.w800)),
          subtitle: Text(hint),
          trailing: const Icon(Icons.chevron_right),
          onTap: onTap,
        ),
      );

  void _call(Map l) => launchUrl(Uri(scheme: 'tel', path: '${l['phone']}'));

  /// Full message with a call button.
  void _open(Map l) => showModalBottomSheet<void>(
        context: context,
        showDragHandle: true,
        isScrollControlled: true,
        builder: (c) => SafeArea(
          child: SingleChildScrollView(
            padding: const EdgeInsets.fromLTRB(20, 0, 20, 20),
            child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              Text('${l['name']}',
                  style: const TextStyle(fontSize: 20, fontWeight: FontWeight.w800)),
              Text('${l['phone'] ?? 'No phone number'}',
                  style: const TextStyle(color: AppColors.grey)),
              const SizedBox(height: 14),
              Text('${l['property']}', style: const TextStyle(fontWeight: FontWeight.w700)),
              const SizedBox(height: 8),
              Container(
                padding: const EdgeInsets.all(14),
                decoration: BoxDecoration(
                    color: AppColors.lightGrey, borderRadius: BorderRadius.circular(14)),
                child: SelectableText('${l['message']}', style: const TextStyle(height: 1.5)),
              ),
              const SizedBox(height: 16),
              FilledButton.icon(
                  onPressed: l['phone'] == null ? null : () => _call(l),
                  icon: const Icon(Icons.call),
                  label: const Text('Call')),
            ]),
          ),
        ),
      );

  Widget _lead(Map l) => Card(
        margin: const EdgeInsets.only(bottom: 12),
        child: ListTile(
          onTap: () => _open(l),
          leading: const CircleAvatar(
              backgroundColor: AppColors.black,
              child: Icon(Icons.person, color: AppColors.white)),
          title: Text('${l['name']}', style: const TextStyle(fontWeight: FontWeight.w800)),
          subtitle: Text('${l['property']}\n${l['message']}',
              maxLines: 2, overflow: TextOverflow.ellipsis),
          isThreeLine: true,
          trailing: const Icon(Icons.chevron_right),
        ),
      );

  @override
  Widget build(BuildContext context) {
    return Column(children: [
      widget.leadsOnly
          ? const DarkHeader('Messages', 'From people interested in your properties',
              icon: Icons.chat_bubble)
          : DarkHeader('Hi, ${Api.user['name']}', 'What do you want to do today?'),
      Expanded(
        child: FutureBuilder<(List, List<Map>)>(
          future: data,
          builder: (context, s) {
            if (s.hasError) {
              return Center(
                  child: TextButton(onPressed: _refresh, child: const Text('Could not load. Tap to retry')));
            }
            if (!s.hasData) return const Center(child: CircularProgressIndicator());
            final (mine, leads) = s.data!;
            return RefreshIndicator(
              onRefresh: _refresh,
              child: ListView(padding: const EdgeInsets.all(20), children: [
                if (widget.leadsOnly) ...[
                  if (leads.isEmpty)
                    const Text('No messages yet. Messages from tenants appear here.',
                        textAlign: TextAlign.center),
                  for (final l in leads) _lead(l),
                ] else ...[
                  Row(children: [
                    _stat('${mine.length}', 'My properties', 1),
                    const SizedBox(width: 12),
                    _stat('${leads.length}', 'Messages', 2),
                  ]),
                  _action(Icons.add_home, 'Post a property', 'Sell, rent or lease in a few taps',
                      () async {
                    await Navigator.push(
                        context, MaterialPageRoute(builder: (_) => const PostPropertyScreen()));
                    if (mounted) _refresh();
                  }),
                  _action(Icons.home_work, 'My properties', 'See what you posted', () => widget.go(1)),
                  _action(Icons.call, 'Call buyers', 'People waiting for your reply', () => widget.go(2)),
                  _action(Icons.search, 'Explore market', 'See all properties and prices', () {
                    Navigator.push(context,
                        MaterialPageRoute(builder: (_) => const MarketplaceScreen()));
                  }),
                ],
              ]),
            );
          },
        ),
      ),
    ]);
  }
}
