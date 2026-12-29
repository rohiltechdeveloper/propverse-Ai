import 'dart:async';
import 'package:flutter/material.dart';
import '../../api.dart';
import '../../service_types.dart';
import '../../theme.dart';
import '../../widgets.dart';

class JobsTab extends StatefulWidget {
  const JobsTab({super.key});

  @override
  State<JobsTab> createState() => _JobsTabState();
}

class _JobsTabState extends State<JobsTab> {
  List<dynamic> available = [];
  List<dynamic> mine = [];
  bool loading = true;
  String? error;
  Timer? timer;

  @override
  void initState() {
    super.initState();
    load();
    // Load new jobs automatically
    timer = Timer.periodic(
        const Duration(seconds: 30), (_) => load(silent: true));
  }

  @override
  void dispose() {
    timer?.cancel();
    super.dispose();
  }

  Future<void> load({bool silent = false}) async {
    if (!silent) {
      setState(() {
        loading = true;
        error = null;
      });
    }
    try {
      final res = await Future.wait([Api.availableJobs(), Api.myJobs()]);
      if (!mounted) return;
      setState(() {
        available = res[0];
        mine = res[1];
        error = null;
      });
    } catch (e) {
      if (mounted && !silent) setState(() => error = errText(e));
    } finally {
      if (mounted && !silent) setState(() => loading = false);
    }
  }

  Future<void> act(Future<void> Function() fn, {String? done}) async {
    try {
      await fn();
      if (mounted && done != null) snack(context, done);
    } catch (e) {
      if (mounted) snack(context, errText(e));
    }
    await load(silent: true);
  }

  Widget jobCard(Map j, {bool isAvailable = false}) {
    final status = j['status'] as String;
    final desc = (j['description'] ?? '').toString();
    final urgent = j['priority'] == 'urgent';
    final s = serviceInfo(j['service_type']);
    final address = (j['address'] ?? '').toString();
    final when = scheduleText(j);
    final customer = j['customer_name'];
    final rating = j['rating'];
    final review = (j['review'] ?? '').toString();

    Widget? button;
    if (isAvailable) {
      button = ElevatedButton(
          onPressed: () => act(() => Api.acceptJob(j['id']),
              done: 'Job accepted. Check the Active tab'),
          child: const Text('Accept Job'));
    } else if (status == 'assigned') {
      button = ElevatedButton(
          onPressed: () => act(() => Api.updateStatus(j['id'], 'in_progress')),
          child: const Text('Start Work'));
    } else if (status == 'in_progress') {
      button = ElevatedButton(
          onPressed: () => act(() => Api.updateStatus(j['id'], 'completed'),
              done: 'Job completed'),
          child: const Text('Mark Completed'));
    }

    return Card(
      margin: const EdgeInsets.only(bottom: 12),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(children: [
              Icon(s.icon, size: 20),
              const SizedBox(width: 8),
              Expanded(
                child: Text('${j['title']}',
                    style: const TextStyle(
                        fontSize: 16, fontWeight: FontWeight.w700)),
              ),
              if (urgent) const Pill('URGENT', filled: true),
            ]),
            const SizedBox(height: 4),
            Text(s.label,
                style: const TextStyle(fontSize: 12, color: AppColors.grey)),
            if (!isAvailable) ...[
              const SizedBox(height: 8),
              Align(
                alignment: Alignment.centerLeft,
                child:
                    Pill(statusLabel(status), filled: isFilledStatus(status)),
              ),
            ],
            if (desc.isNotEmpty) ...[
              const SizedBox(height: 8),
              Text(desc, style: const TextStyle(color: AppColors.grey)),
            ],
            if (when.isNotEmpty) InfoRow(Icons.event_outlined, when),
            if (isAvailable)
              const InfoRow(Icons.lock_outline,
                  'Address and contact are shown after you accept'),
            if (!isAvailable && address.isNotEmpty)
              InfoRow(Icons.location_on_outlined, address),
            if (!isAvailable && customer != null)
              InfoRow(Icons.person_outline,
                  '$customer  ${j['customer_phone'] ?? ''}',
                  bold: true),
            if (rating != null) ...[
              const SizedBox(height: 10),
              StarRow(rating as int),
              if (review.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Text(review,
                      style: const TextStyle(
                          fontSize: 13, color: AppColors.darkGrey)),
                ),
            ],
            if (button != null) ...[const SizedBox(height: 14), button],
          ],
        ),
      ),
    );
  }

  Widget list(List<dynamic> items, String empty, IconData icon,
      {bool isAvailable = false}) {
    return RefreshIndicator(
      color: AppColors.black,
      onRefresh: () => load(silent: true),
      child: items.isEmpty
          ? ListView(
              physics: const AlwaysScrollableScrollPhysics(),
              children: [
                const SizedBox(height: 120),
                error != null
                    ? Center(child: Text(error!))
                    : EmptyState(icon, empty),
              ],
            )
          : ListView.builder(
              physics: const AlwaysScrollableScrollPhysics(),
              padding: const EdgeInsets.all(16),
              itemCount: items.length,
              itemBuilder: (_, i) => jobCard(items[i], isAvailable: isAvailable),
            ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final active =
        mine.where((j) => j['status'] == 'assigned' || j['status'] == 'in_progress').toList();
    final done = mine
        .where((j) => j['status'] == 'completed' || j['status'] == 'cancelled')
        .toList();
    return DefaultTabController(
      length: 3,
      child: Column(children: [
        Material(
          color: AppColors.black,
          child: TabBar(tabs: [
            Tab(text: 'New (${available.length})'),
            Tab(text: 'Active (${active.length})'),
            Tab(text: 'History (${done.length})'),
          ]),
        ),
        Expanded(
          child: loading
              ? const Center(
                  child: CircularProgressIndicator(color: AppColors.black))
              : TabBarView(children: [
                  list(available, 'No new jobs right now',
                      Icons.work_outline,
                      isAvailable: true),
                  list(active, 'No active jobs', Icons.handyman_outlined),
                  list(done, 'No completed jobs yet', Icons.history),
                ]),
        ),
      ]),
    );
  }
}
