import 'dart:async';

import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../core/api.dart';
import '../screens/job_screen.dart';
import '../theme.dart';
import 'ui_kit.dart';

String _words(Object? v) => '${v ?? ''}'.replaceAll('_', ' ');

/// Small "Tier 1 - Critical" label for job cards. Hidden if not analysed.
class TierChip extends StatelessWidget {
  final int id;
  const TierChip(this.id, {super.key});
  static final _cache = <String, Future<Map<String, dynamic>?>>{};

  @override
  Widget build(BuildContext context) => FutureBuilder(
        future: _cache.putIfAbsent('$id-${DateTime.now().minute}', () => Api.workflow(id)),
        builder: (_, s) => s.data?['tier'] == null
            ? const SizedBox.shrink()
            : Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Chip(
                    avatar: const Icon(Icons.auto_awesome, size: 14),
                    label: Text('${s.data!['tier']}')),
              ),
      );
}

/// AI analysis on the job screen, with accept / decline for a targeted offer.
class AiCard extends StatefulWidget {
  final int id;
  final VoidCallback onChanged;
  const AiCard(this.id, {super.key, required this.onChanged});
  @override
  State<AiCard> createState() => _AiCardState();
}

class _AiCardState extends State<AiCard> {
  Map<String, dynamic>? w;
  int? me;
  bool busy = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final flow = await Api.workflow(widget.id);
      final id = Api.myId;
      if (mounted) setState(() { w = flow; me = id; });
    } catch (_) {} // job screen still works without AI
  }

  Future<void> _respond(String decision) async {
    setState(() => busy = true);
    try {
      await Api.respondOffer(widget.id, decision);
      Api.notify();
      await _load();
      widget.onChanged();
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    }
    if (mounted) setState(() => busy = false);
  }

  @override
  Widget build(BuildContext context) {
    final offered = w != null &&
        me != null &&
        w!['active_offer_technician_id'] == me &&
        w!['technician_acceptance_status'] != 'accepted';
    return AppCard(
      color: AppColors.lightGrey,
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        const Row(children: [
          Icon(Icons.auto_awesome, size: 20),
          SizedBox(width: 10),
          Text('AI analysis', style: TextStyle(fontWeight: FontWeight.w800)),
        ]),
        const SizedBox(height: 8),
        if (w?['tier'] == null)
          const Text('Not analysed yet.')
        else ...[
          Text('${w!['tier']}', style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 17)),
          if (w!['tenant_approval_required'] == true)
            Text('Tenant approval: ${_words(w!['tenant_approval_status'])}'),
          if (w!['owner_approval_required'] == true)
            Text('Owner approval: ${_words(w!['owner_approval_status'])}'),
          Text('Offer: ${_words(w!['technician_acceptance_status'])}'),
          if (offered)
            Row(children: [
              TextButton(onPressed: busy ? null : () => _respond('accept'), child: const Text('Accept')),
              TextButton(onPressed: busy ? null : () => _respond('decline'), child: const Text('Decline')),
            ]),
        ],
      ]),
    );
  }
}

/// Bell with unread count: job status updates and AI messages for this technician.
class NotificationBell extends StatefulWidget {
  const NotificationBell({super.key});
  @override
  State<NotificationBell> createState() => _NotificationBellState();
}

class _NotificationBellState extends State<NotificationBell> {
  List<Map> items = [];
  Set<String> read = {};
  Timer? _timer;

  static const _status = {
    'assigned': 'Job assigned to you',
    'completed': 'Job completed',
    'cancelled': 'Job cancelled',
  };

  String get _key => 'read_${Api.myId}';
  String _id(Map n) => '${n['job']}:${n['event_id']}';
  int get unread => items.where((n) => !read.contains(_id(n))).length;

  @override
  void initState() {
    super.initState();
    Api.refresh.addListener(_load);
    _load();
    _timer = Timer.periodic(const Duration(seconds: 30), (_) => _load());
  }

  @override
  void dispose() {
    _timer?.cancel();
    Api.refresh.removeListener(_load);
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final jobs = await Api.myJobs();
      final flows = await Future.wait(jobs.map((j) async {
        try {
          return await Api.workflow(j.id);
        } catch (_) {
          return null; // no AI data: still show the status updates
        }
      }));
      final prefs = await SharedPreferences.getInstance();
      final list = <Map>[
        for (final j in jobs)
          if (_status.containsKey(j.status))
            {
              'job': j.id,
              'event_id': 'status_${j.status}',
              'subject': _status[j.status],
              'message': j.title,
              'created_at': j.createdAt?.toIso8601String() ?? '',
            },
        for (var i = 0; i < jobs.length; i++)
          for (final n in (flows[i]?['notifications'] as List? ?? []))
            if (n['recipient_role'] == 'service_provider') {...n as Map, 'job': jobs[i].id}
      ]..sort((a, b) => '${a['created_at']}'.compareTo('${b['created_at']}'));
      if (!mounted) return;
      setState(() {
        items = list;
        read = (prefs.getStringList(_key) ?? []).toSet();
      });
    } catch (_) {}
  }

  Future<void> _open() async {
    final job = showModalBottomSheet<int>(
      context: context,
      showDragHandle: true,
      builder: (c) => SafeArea(
        child: ListView(shrinkWrap: true, children: [
          if (items.isEmpty) const ListTile(title: Text('No notifications')),
          for (final n in items.reversed)
            ListTile(
              leading: const Icon(Icons.notifications_rounded),
              title: Text('${n['subject'] ?? 'Job #${n['job']}'}'),
              subtitle: Text('${n['message']}'),
              onTap: () => Navigator.pop(c, n['job'] as int),
            ),
        ]),
      ),
    );
    final opened = {...read, ...items.map(_id)};
    setState(() => read = opened);
    (await SharedPreferences.getInstance()).setStringList(_key, opened.toList());
    final id = await job;
    if (id != null && mounted) {
      Navigator.push(context, MaterialPageRoute(builder: (_) => JobScreen(id: id)));
    }
  }

  @override
  Widget build(BuildContext context) {
    return IconButton(
      tooltip: 'Notifications',
      onPressed: _open,
      icon: Badge(
        isLabelVisible: unread > 0,
        label: Text('$unread'),
        child: const Icon(Icons.notifications_rounded),
      ),
    );
  }
}