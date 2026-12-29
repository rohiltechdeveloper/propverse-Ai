// ignore_for_file: unnecessary_string_interpolations

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:url_launcher/url_launcher.dart';

import '../core/api.dart';
import '../core/models.dart';
import '../theme.dart';
import '../ui/ai_widgets.dart';
import '../ui/job_photos.dart';
import '../ui/ui_kit.dart';

/// Current / past job: stages like a trip (On the way -> Arrived -> Working -> Completed).
class JobScreen extends StatefulWidget {
  final int id;
  const JobScreen({super.key, required this.id});

  @override
  State<JobScreen> createState() => _JobScreenState();
}

class _JobScreenState extends State<JobScreen> {
  Booking? b;
  String? error;
  bool busy = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final r = await Api.getBooking(widget.id);
      if (mounted) setState(() => b = r);
    } catch (e) {
      if (mounted) setState(() => error = e.toString());
    }
  }

  Future<void> _do(Future<Booking> Function() f, [String? done]) async {
    setState(() => busy = true);
    try {
      final r = await f();
      Api.notify();
      if (!mounted) return;
      setState(() => b = r);
      if (done != null) showSnack(context, done);
    } catch (e) {
      if (mounted) showSnack(context, e.toString());
    }
    if (mounted) setState(() => busy = false);
  }

  Future<void> _open(String url) async {
    try {
      final ok = await launchUrl(Uri.parse(url), mode: LaunchMode.externalApplication);
      if (!ok && mounted) showSnack(context, 'Could not open this on your device');
    } catch (_) {
      if (mounted) showSnack(context, 'Could not open this on your device');
    }
  }

  Future<void> _release() async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('Release this job?'),
        content: const Text('It goes back to other professionals and will not be offered to you again.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Keep it')),
          TextButton(onPressed: () => Navigator.pop(c, true), child: const Text('Release')),
        ],
      ),
    );
    if (ok != true) return;
    await _do(() => Api.release(widget.id));
    if (mounted) Navigator.pop(context);
  }

  Future<void> _complete() async {
    // The backend requires a price; no payment is collected, so send 0.
    _do(() => Api.complete(widget.id, 0), 'Job completed. Well done!');
  }

  Widget _info(IconData icon, String label, String? value) {
    if (value == null || value.isEmpty) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 8),
      child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Icon(icon, size: 19, color: AppColors.grey),
        const SizedBox(width: 12),
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(label, style: const TextStyle(color: AppColors.grey, fontSize: 12)),
            const SizedBox(height: 2),
            SelectableText(value, style: const TextStyle(fontWeight: FontWeight.w600, height: 1.3)),
          ]),
        ),
      ]),
    );
  }

  Widget _quick(IconData icon, String label, VoidCallback tap) => Expanded(
        child: GestureDetector(
          onTap: tap,
          child: Container(
            padding: const EdgeInsets.symmetric(vertical: 14),
            decoration: BoxDecoration(color: AppColors.lightGrey, borderRadius: BorderRadius.circular(16)),
            child: Column(children: [
              Icon(icon, size: 22),
              const SizedBox(height: 6),
              Text(label, style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 12.5)),
            ]),
          ),
        ),
      );

  Widget? _actions(Booking bk) {
    final w = <Widget>[];
    if (bk.status == 'accepted' && bk.arrivedAt == null) {
      w.add(FilledButton(
          onPressed: busy ? null : () => _do(() => Api.arrived(bk.id), 'Customer notified that you arrived'),
          child: const Text("I've arrived")));
    }
    if (bk.status == 'accepted' && bk.arrivedAt != null) {
      w.add(FilledButton(
          onPressed: busy ? null : () => _do(() => Api.start(bk.id), 'Work started'),
          child: const Text('Start job')));
    }
    if (bk.status == 'in_progress') {
      w.add(FilledButton(onPressed: busy ? null : _complete, child: const Text('Complete job')));
    }
    if (bk.status == 'accepted') {
      w.add(OutlinedButton(onPressed: busy ? null : _release, child: const Text('Release job')));
    }
    if (w.isEmpty) return null;
    return SafeArea(
      child: Padding(
        padding: const EdgeInsets.fromLTRB(20, 8, 20, 12),
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          for (var i = 0; i < w.length; i++) ...[
            if (i > 0) const SizedBox(height: 10),
            w[i],
          ],
        ]),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final bk = b;
    return Scaffold(
      appBar: AppBar(title: const Text('Job')),
      body: bk == null
          ? Center(
              child: error != null
                  ? Padding(padding: const EdgeInsets.all(24), child: Text(error!))
                  : const CircularProgressIndicator())
          : RefreshIndicator(
              onRefresh: _load,
              child: ListView(
                physics: const AlwaysScrollableScrollPhysics(),
                padding: const EdgeInsets.fromLTRB(20, 4, 20, 24),
                children: [
                  _Header(bk),
                  const SizedBox(height: 16),
                  AiCard(bk.id, onChanged: _load),
                  const SizedBox(height: 16),
                  if (bk.status == 'cancelled')
                    AppCard(
                      color: AppColors.lightGrey,
                      child: Row(children: [
                        const Icon(Icons.cancel_outlined, color: AppColors.darkGrey),
                        const SizedBox(width: 12),
                        Expanded(
                            child: Text(
                                bk.cancelReason?.isNotEmpty == true
                                    ? 'Cancelled: ${bk.cancelReason}'
                                    : 'The customer cancelled this job.',
                                style: const TextStyle(fontWeight: FontWeight.w600))),
                      ]),
                    )
                  else
                    AppCard(child: _Stages(bk)),
                  if (bk.status == 'accepted' || bk.status == 'in_progress' || bk.status == 'completed') ...[
                    const SizedBox(height: 16),
                    AppCard(
                      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                        const Text('Work photos', style: TextStyle(fontWeight: FontWeight.w800)),
                        const SizedBox(height: 10),
                        JobPhotos(bk.id),
                      ]),
                    ),
                  ],
                  if (bk.isActive && bk.address != null) ...[
                    const SizedBox(height: 14),
                    Row(children: [
                      if (bk.customer?['phone'] != null) ...[
                        _quick(Icons.call_rounded, 'Call', () => _open('tel:${bk.customer!['phone']}')),
                        const SizedBox(width: 10),
                      ],
                      _quick(Icons.navigation_rounded, 'Navigate', () => _open(
                          'https://www.google.com/maps/search/?api=1&query=${Uri.encodeComponent(bk.address!)}')),
                      const SizedBox(width: 10),
                      _quick(Icons.copy_rounded, 'Copy address', () async {
                        await Clipboard.setData(ClipboardData(text: bk.address!));
                        if (context.mounted) showSnack(context, 'Address copied');
                      }),
                    ]),
                  ],
                  const SizedBox(height: 16),
                  AppCard(
                    child: Column(children: [
                      _info(Icons.build_outlined, 'Service', serviceByKey(bk.serviceType).label),
                      _info(Icons.list_alt_rounded, 'Problems', bk.issues.join('  •  ')),
                      _info(Icons.notes_rounded, 'Details', bk.description),
                      _info(Icons.location_on_outlined, 'Address', bk.address ?? '${bk.area ?? ''}'),
                      _info(Icons.flag_outlined, 'Priority', bk.priority[0].toUpperCase() + bk.priority.substring(1)),
                      _info(Icons.event_outlined, 'Customer wants', bk.scheduledAt == null ? null : fmtDate(bk.scheduledAt)),
                      _info(Icons.schedule_rounded, 'Posted', fmtDate(bk.createdAt)),
                    ]),
                  ),
                  if (bk.customer != null) ...[
                    const SizedBox(height: 16),
                    AppCard(
                      child: Row(children: [
                        CircleAvatar(
                          radius: 22,
                          backgroundColor: AppColors.black,
                          child: Text((bk.customer!['name']?.toString() ?? '?').characters.first.toUpperCase(),
                              style: const TextStyle(color: AppColors.white, fontWeight: FontWeight.w800)),
                        ),
                        const SizedBox(width: 14),
                        Expanded(
                          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                            const Text('CUSTOMER',
                                style: TextStyle(fontSize: 10.5, fontWeight: FontWeight.w800, letterSpacing: 1, color: AppColors.grey)),
                            const SizedBox(height: 2),
                            Text(bk.customer!['name']?.toString() ?? '',
                                style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 16)),
                            if (bk.customer!['phone'] != null)
                              SelectableText(bk.customer!['phone'].toString(),
                                  style: const TextStyle(color: AppColors.grey)),
                          ]),
                        ),
                      ]),
                    ),
                  ],
                  if (bk.rating != null) ...[
                    const SizedBox(height: 16),
                    AppCard(
                      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                        const Text('Customer rating', style: TextStyle(color: AppColors.grey, fontSize: 12)),
                        const SizedBox(height: 6),
                        Row(children: [
                          for (var i = 1; i <= 5; i++)
                            Icon(i <= bk.rating! ? Icons.star_rounded : Icons.star_outline_rounded, size: 24),
                        ]),
                        if (bk.review != null && bk.review!.isNotEmpty) ...[
                          const SizedBox(height: 8),
                          Text(bk.review!, style: const TextStyle(height: 1.4)),
                        ],
                      ]),
                    ),
                  ],
                ],
              ),
            ),
      bottomNavigationBar: bk == null ? null : _actions(bk),
    );
  }
}

class _Header extends StatelessWidget {
  final Booking b;
  const _Header(this.b);

  @override
  Widget build(BuildContext context) {
    final s = serviceByKey(b.serviceType);
    return Container(
      padding: const EdgeInsets.all(20),
      decoration: BoxDecoration(color: AppColors.black, borderRadius: BorderRadius.circular(24)),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          Container(
            width: 46,
            height: 46,
            decoration: BoxDecoration(color: AppColors.darkGrey, borderRadius: BorderRadius.circular(14)),
            child: Icon(s.icon, color: AppColors.white),
          ),
          const Spacer(),
          StatusChip(b.status, onDark: true),
        ]),
        const SizedBox(height: 18),
        Text(b.title,
            style: const TextStyle(
                color: AppColors.white, fontSize: 21, fontWeight: FontWeight.w800, height: 1.2, letterSpacing: -.3)),
        const SizedBox(height: 6),
        Text('${s.worker} job  •  #${b.id}', style: const TextStyle(color: AppColors.onDarkMuted, fontSize: 13)),
      ]),
    );
  }
}

class _Stages extends StatelessWidget {
  final Booking b;
  const _Stages(this.b);

  @override
  Widget build(BuildContext context) {
    const steps = ['On the way', 'Arrived', 'Working', 'Completed'];
    final cur = b.status == 'completed'
        ? 3
        : b.status == 'in_progress'
            ? 2
            : (b.arrivedAt != null ? 1 : 0);
    return Column(children: [
      for (var i = 0; i < steps.length; i++)
        SizedBox(
          height: i == steps.length - 1 ? 26 : 54,
          child: Row(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            SizedBox(
              width: 26,
              child: Column(children: [
                Container(
                  width: 26,
                  height: 26,
                  decoration: BoxDecoration(
                    color: i <= cur ? AppColors.black : AppColors.white,
                    shape: BoxShape.circle,
                    border: Border.all(color: i <= cur ? AppColors.black : AppColors.border, width: 1.6),
                  ),
                  child: i <= cur ? const Icon(Icons.check_rounded, size: 16, color: AppColors.white) : null,
                ),
                if (i != steps.length - 1)
                  Expanded(
                    child: Container(
                      width: 2,
                      margin: const EdgeInsets.symmetric(vertical: 3),
                      color: i < cur ? AppColors.black : AppColors.border,
                    ),
                  ),
              ]),
            ),
            const SizedBox(width: 14),
            Padding(
              padding: const EdgeInsets.only(top: 3),
              child: Text(steps[i],
                  style: TextStyle(
                      fontWeight: i <= cur ? FontWeight.w800 : FontWeight.w500,
                      color: i <= cur ? AppColors.black : AppColors.grey)),
            ),
          ]),
        ),
    ]);
  }
}