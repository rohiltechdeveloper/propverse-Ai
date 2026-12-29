import 'dart:async';

import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../core/api.dart';
import '../screens/booking_detail_screen.dart';
import '../theme.dart';
import 'ui_kit.dart';

/// Bell with unread count: job status updates and AI workflow messages.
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
    'assigned': 'Technician assigned',
    'in_progress': 'Work started',
    'completed': 'Job completed',
    'cancelled': 'Job cancelled',
  };

  String get _key => 'read_${Api.name}';
  String _id(Map n) => '${n['booking']}:${n['event_id']}';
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
      final prefs = await SharedPreferences.getInstance();
      final bookings = await Api.myBookings();
      final flows = await Future.wait(bookings.map((b) => Api.workflow(b.id)));
      final list = <Map>[
        for (final b in bookings)
          if (_status.containsKey(b.status))
            {
              'booking': b.id,
              'event_id': 'status_${b.status}',
              'subject': _status[b.status],
              'message': b.title,
              'created_at': b.createdAt?.toIso8601String() ?? '',
            },
        for (var i = 0; i < bookings.length; i++)
          for (final n in (flows[i]?['notifications'] as List? ?? []))
            if (n['recipient_role'] == 'tenant')
              {...n as Map, 'booking': bookings[i].id},
      ]..sort((a, b) => '${b['created_at']}'.compareTo('${a['created_at']}'));
      if (!mounted) return;
      setState(() {
        items = list;
        read = (prefs.getStringList(_key) ?? []).toSet();
      });
    } catch (_) {} // offline: keep what we have
  }

  Future<void> _open() async {
    await _load();
    if (!mounted) return;
    final shown = List<Map>.of(items);
    final picked = showModalBottomSheet<int>(
      context: context,
      showDragHandle: true,
      builder: (c) => SafeArea(
        child: shown.isEmpty
            ? const EmptyState(
                icon: Icons.notifications_none_rounded,
                title: 'No notifications',
                subtitle: 'Updates on your bookings appear here.',
              )
            : ListView(
                shrinkWrap: true,
                children: [
                  for (final n in shown)
                    ListTile(
                      leading: Icon(
                        read.contains(_id(n))
                            ? Icons.notifications_none_rounded
                            : Icons.notifications_active_rounded,
                      ),
                      title: Text(
                        '${n['subject'] ?? 'Booking #${n['booking']}'}',
                      ),
                      subtitle: Text('${n['message']}'),
                      onTap: () => Navigator.pop(c, n['booking'] as int),
                    ),
                ],
              ),
      ),
    );
    final booking = await picked;
    // Opening the list marks everything in it as read.
    final seen = {...read, ...shown.map(_id)};
    (await SharedPreferences.getInstance()).setStringList(_key, seen.toList());
    if (!mounted) return;
    setState(() => read = seen);
    if (booking != null) {
      Navigator.push(
        context,
        MaterialPageRoute(builder: (_) => BookingDetailScreen(id: booking)),
      );
    }
  }

  @override
  Widget build(BuildContext context) => CircleAvatar(
    radius: 26,
    backgroundColor: AppColors.white,
    child: IconButton(
      tooltip: 'Notifications',
      onPressed: _open,
      icon: Badge(
        isLabelVisible: unread > 0,
        label: Text('$unread'),
        child: const Icon(Icons.notifications_rounded, color: AppColors.black),
      ),
    ),
  );
}