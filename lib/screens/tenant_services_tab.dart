// ignore_for_file: duplicate_ignore, unused_import

// ignore_for_file: unused_import

import 'package:flutter/material.dart';

import '../core/api.dart';
import '../core/models.dart';
import '../theme.dart';
import '../ui/dark_header.dart';
import '../ui/ui_kit.dart';
import 'booking_detail_screen.dart';

/// The tenant's bookings grouped by the backend's AI tier.
class TenantServicesTab extends StatefulWidget {
  const TenantServicesTab({super.key});
  @override
  State<TenantServicesTab> createState() => _TenantServicesTabState();
}

class _TenantServicesTabState extends State<TenantServicesTab> {
  static const groups = ['Tier 1 - Critical', 'Tier 2 - Urgent', 'Tier 3 - Routine', 'Not analysed'];

  List<Booking> bookings = [];
  Map<int, Map<String, dynamic>?> flows = {};
  int? busy; // booking being sent to the backend
  String? error;

  @override
  void initState() {
    super.initState();
    Api.refresh.addListener(_load);
    _load();
  }

  @override
  void dispose() {
    Api.refresh.removeListener(_load);
    super.dispose();
  }

  // Each booking is tried once per app run; the button stays for a retry.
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

  Future<void> _load() async {
    try {
      final list = (await Api.myBookings()).where((b) => b.isActive).toList();
      final result = await Future.wait(list.map((b) => Api.workflow(b.id)));
      if (!mounted) return;
      setState(() {
        bookings = list;
        flows = {for (var i = 0; i < list.length; i++) list[i].id: result[i]};
        error = null;
      });
      _autoAnalyse();
    } catch (e) {
      if (mounted) setState(() => error = e.toString());
    }
  }

  Future<void> _run(int id, Future<void> Function() action) async {
    setState(() => busy = id);
    String? failed;
    try {
      await action();
    } catch (e) {
      failed = e.toString();
    }
    await _load();
    if (!mounted) return;
    setState(() => busy = null);
    if (failed != null) showSnack(context, failed);
  }

  String _group(Booking b) {
    final t = flows[b.id]?['tier'];
    return groups.contains(t) ? t as String : groups.last;
  }

  Widget _card(Booking b) {
    final f = flows[b.id];
    final pending = f?['tenant_approval_required'] == true && f?['tenant_approval_status'] == 'pending';
    final text = [b.title, ...b.issues, b.description ?? ''].where((e) => e.isNotEmpty).join('. ');
    return Padding(
      padding: const EdgeInsets.fromLTRB(20, 0, 20, 10),
      child: AppCard(
        onTap: () => Navigator.push(
            context, MaterialPageRoute(builder: (_) => BookingDetailScreen(id: b.id))),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(b.title, style: const TextStyle(fontWeight: FontWeight.w800)),
          const SizedBox(height: 8),
          StatusChip(b.status),
          if (busy == b.id)
            const Padding(padding: EdgeInsets.only(top: 10), child: LinearProgressIndicator())
          else if (f?['tier'] == null)
            TextButton(
                onPressed: busy == null ? () => _run(b.id, () => Api.triage(b.id, text)) : null,
                child: const Text('Analyse with AI'))
          else if (pending)
            Row(children: [
              TextButton(
                  onPressed: () => _run(b.id, () => Api.tenantApproval(b.id, 'approved')),
                  child: const Text('Approve')),
              TextButton(
                  onPressed: () => _run(b.id, () => Api.tenantApproval(b.id, 'rejected')),
                  child: const Text('Reject')),
            ]),
        ]),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: RefreshIndicator(
        onRefresh: _load,
        child: ListView(
          physics: const AlwaysScrollableScrollPhysics(),
          padding: const EdgeInsets.only(bottom: 24),
          children: [
            DarkHeader('Services', '${bookings.length} active requests',
                Icons.home_repair_service_rounded),
            const SizedBox(height: 10),
            if (bookings.isEmpty && error == null)
              const EmptyState(
                  icon: Icons.inbox_outlined,
                  title: 'No bookings yet',
                  subtitle: 'Submit an issue from the Booking tab.'),
            if (error != null) Padding(padding: const EdgeInsets.all(12), child: Text(error!)),
            for (final g in groups)
              if (bookings.any((b) => _group(b) == g)) ...[
                Padding(
                  padding: const EdgeInsets.fromLTRB(20, 12, 20, 10),
                  child: Text(g, style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 16)),
                ),
                for (final b in bookings.where((b) => _group(b) == g)) _card(b),
              ],
          ],
        ),
      ),
    );
  }
}