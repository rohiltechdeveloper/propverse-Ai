// ignore_for_file: unnecessary_underscores

import 'dart:async';

import 'package:flutter/material.dart';

import '../core/api.dart';
import '../push.dart';
import '../core/geo.dart';
import '../core/models.dart';
import '../theme.dart';
import '../ui/ai_widgets.dart';
import '../ui/ui_kit.dart';
import 'job_screen.dart';

const offerSeconds = 45;

/// Work tab: GO online -> job offers with a countdown -> accept / decline -> current job.
class DriveTab extends StatefulWidget {
  const DriveTab({super.key});
  @override
  State<DriveTab> createState() => _DriveTabState();
}

class _DriveTabState extends State<DriveTab> with SingleTickerProviderStateMixin {
  late final AnimationController pulse =
      AnimationController(vsync: this, duration: const Duration(milliseconds: 2200))..repeat();
  Timer? poll;
  List<Booking> offers = [];
  Booking? active;
  final Map<int, DateTime> seenAt = {};
  final Set<int> missed = {};
  bool toggling = false;
  String? error;

  bool get online => Api.profile?.available == true;

  @override
  void initState() {
    super.initState();
    startPush();
    Api.refresh.addListener(_refresh);
    poll = Timer.periodic(const Duration(seconds: 8), (_) => _refresh());
    _refresh();
  }

  @override
  void dispose() {
    poll?.cancel();
    pulse.dispose();
    Api.refresh.removeListener(_refresh);
    super.dispose();
  }

  Future<void> _refresh() async {
    try {
      final mine = await Api.myJobs();
      final act = mine.where((b) => b.isActive).toList();
      List<Booking> offs = [];
      if (online) {
        try {
          final pos = await currentPosition();
          if (pos != null) await Api.sendMyLocation(pos.latitude, pos.longitude);
        } catch (_) {}
      }
      if (online && act.isEmpty) offs = await Api.availableJobs();
      if (!mounted) return;
      for (final o in offs) {
        seenAt.putIfAbsent(o.id, () => DateTime.now());
      }
      setState(() {
        active = act.isEmpty ? null : act.first;
        offers = offs;
        error = null;
      });
    } catch (e) {
      if (mounted) setState(() => error = e.toString());
    }
  }

  Future<void> _toggle() async {
    setState(() => toggling = true);
    try {
      await Api.setAvailable(!online);
      seenAt.clear();
      missed.clear();
      await _refresh();
    } catch (e) {
      if (mounted) showSnack(context, e.toString());
    }
    if (mounted) setState(() => toggling = false);
  }

  Future<void> _accept(Booking b) async {
    try {
      await Api.accept(b.id);
      Api.notify();
      if (!mounted) return;
      await Navigator.push(context, MaterialPageRoute(builder: (_) => JobScreen(id: b.id)));
      _refresh();
    } catch (e) {
      if (mounted) {
        showSnack(context, e.toString());
        setState(() => missed.add(b.id));
      }
    }
  }

  Future<void> _decline(Booking b) async {
    setState(() => missed.add(b.id));
    try {
      await Api.decline(b.id);
    } catch (_) {}
  }

  @override
  Widget build(BuildContext context) {
    final shown = offers.where((o) => !missed.contains(o.id)).toList();
    final skills = [for (final k in Api.profile?.skills ?? <String>[]) serviceByKey(k)];

    return Scaffold(
      body: SafeArea(
        child: RefreshIndicator(
          onRefresh: _refresh,
          child: ListView(
            physics: const AlwaysScrollableScrollPhysics(),
            padding: const EdgeInsets.fromLTRB(20, 14, 20, 28),
            children: [
              Row(children: [
                const AppLogo(size: 42),
              ]),
              const SizedBox(height: 22),
              Row(children: [
                Expanded(child: Text('Hi, ${Api.firstName}',
                  style: const TextStyle(fontSize: 28, fontWeight: FontWeight.w800, letterSpacing: -.7))),
                const NotificationBell(),
              ]),
              const SizedBox(height: 4),
              Text(online ? "You're online" : "You're offline", style: const TextStyle(color: AppColors.grey)),
              const SizedBox(height: 22),
              // ---------- GO button ----------
              Center(
                child: SizedBox(
                  width: 230,
                  height: 230,
                  child: Stack(alignment: Alignment.center, children: [
                    if (online)
                      AnimatedBuilder(
                        animation: pulse,
                        builder: (_, __) => Stack(alignment: Alignment.center, children: [
                          for (final off in const [0.0, 0.5])
                            Builder(builder: (_) {
                              final v = (pulse.value + off) % 1.0;
                              return Opacity(
                                opacity: (1 - v) * .35,
                                child: Container(
                                  width: 150 + 80 * v,
                                  height: 150 + 80 * v,
                                  decoration: const BoxDecoration(color: AppColors.black, shape: BoxShape.circle),
                                ),
                              );
                            }),
                        ]),
                      ),
                    GestureDetector(
                      onTap: toggling ? null : _toggle,
                      child: AnimatedContainer(
                        duration: const Duration(milliseconds: 250),
                        width: 150,
                        height: 150,
                        decoration: BoxDecoration(
                          color: online ? AppColors.white : AppColors.black,
                          shape: BoxShape.circle,
                          border: Border.all(color: AppColors.black, width: 4),
                          boxShadow: const [BoxShadow(color: Color(0x33000000), blurRadius: 24, offset: Offset(0, 10))],
                        ),
                        child: Center(
                          child: toggling
                              ? CircularProgressIndicator(color: online ? AppColors.black : AppColors.white)
                              : Column(mainAxisSize: MainAxisSize.min, children: [
                                  Icon(online ? Icons.stop_rounded : Icons.power_settings_new_rounded,
                                      size: 38, color: online ? AppColors.black : AppColors.white),
                                  const SizedBox(height: 2),
                                  Text(online ? 'STOP' : 'GO',
                                      style: TextStyle(
                                          fontSize: 22,
                                          fontWeight: FontWeight.w900,
                                          letterSpacing: 2,
                                          color: online ? AppColors.black : AppColors.white)),
                                ]),
                        ),
                      ),
                    ),
                  ]),
                ),
              ),
              const SizedBox(height: 8),
              Center(
                child: Text(
                    online
                        ? (active != null ? 'Finish your current job to get new requests' : 'Looking for jobs near you...')
                        : 'Tap GO to start receiving job requests',
                    textAlign: TextAlign.center,
                    style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 15)),
              ),
              if (skills.isNotEmpty) ...[
                const SizedBox(height: 12),
                Wrap(alignment: WrapAlignment.center, spacing: 8, runSpacing: 8, children: [
                  for (final s in skills)
                    Container(
                      padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 6),
                      decoration: BoxDecoration(color: AppColors.lightGrey, borderRadius: BorderRadius.circular(20)),
                      child: Row(mainAxisSize: MainAxisSize.min, children: [
                        Icon(s.icon, size: 14),
                        const SizedBox(width: 5),
                        Text(s.worker, style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700)),
                      ]),
                    ),
                ]),
              ],
              if (error != null) ...[
                const SizedBox(height: 18),
                ErrorBanner(error!),
              ],
              // ---------- current job ----------
              if (active != null) ...[
                const SizedBox(height: 26),
                const SectionHeader('Current job'),
                _CurrentJobCard(
                  b: active!,
                  onTap: () async {
                    await Navigator.push(context, MaterialPageRoute(builder: (_) => JobScreen(id: active!.id)));
                    _refresh();
                  },
                ),
              ],
              // ---------- offers ----------
              if (online && active == null) ...[
                const SizedBox(height: 26),
                SectionHeader('Job requests', trailing: shown.isEmpty ? null : Text('${shown.length} new', style: const TextStyle(color: AppColors.grey, fontWeight: FontWeight.w700))),
                if (shown.isEmpty)
                  const AppCard(
                    color: AppColors.lightGrey,
                    child: Row(children: [
                      Icon(Icons.radar_rounded, color: AppColors.darkGrey),
                      SizedBox(width: 12),
                      Expanded(
                          child: Text('No requests right now. New jobs for your services appear here instantly.',
                              style: TextStyle(height: 1.4, fontWeight: FontWeight.w600))),
                    ]),
                  )
                else
                  for (final o in shown)
                    Padding(
                      padding: const EdgeInsets.only(bottom: 14),
                      child: _OfferCard(
                        key: ValueKey(o.id),
                        b: o,
                        seenAt: seenAt[o.id] ?? DateTime.now(),
                        onAccept: () => _accept(o),
                        onDecline: () => _decline(o),
                        onExpired: () => setState(() => missed.add(o.id)),
                      ),
                    ),
              ],
            ],
          ),
        ),
      ),
    );
  }
}

class _CurrentJobCard extends StatelessWidget {
  final Booking b;
  final VoidCallback onTap;
  const _CurrentJobCard({required this.b, required this.onTap});

  @override
  Widget build(BuildContext context) {
    final s = serviceByKey(b.serviceType);
    final stage = b.status == 'in_progress' ? 'Work in progress' : (b.arrivedAt != null ? 'You have arrived' : 'On the way');
    return AppCard(
      onTap: onTap,
      child: Row(children: [
        IconBadge(s.icon, dark: true),
        const SizedBox(width: 14),
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(stage.toUpperCase(),
                style: const TextStyle(fontSize: 10.5, fontWeight: FontWeight.w800, letterSpacing: 1, color: AppColors.grey)),
            const SizedBox(height: 3),
            TierChip(b.id),
            Text(b.title, maxLines: 1, overflow: TextOverflow.ellipsis, style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 15.5)),
            const SizedBox(height: 2),
            Text(b.address ?? b.area ?? '', maxLines: 1, overflow: TextOverflow.ellipsis, style: const TextStyle(color: AppColors.grey, fontSize: 12.5)),
          ]),
        ),
        const Icon(Icons.chevron_right_rounded, color: AppColors.grey),
      ]),
    );
  }
}

class _OfferCard extends StatefulWidget {
  final Booking b;
  final DateTime seenAt;
  final VoidCallback onAccept, onDecline, onExpired;
  const _OfferCard({
    super.key,
    required this.b,
    required this.seenAt,
    required this.onAccept,
    required this.onDecline,
    required this.onExpired,
  });

  @override
  State<_OfferCard> createState() => _OfferCardState();
}

class _OfferCardState extends State<_OfferCard> {
  Widget _tag(String t) => Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
        decoration: BoxDecoration(
          border: Border.all(color: const Color(0x55FFFFFF)),
          borderRadius: BorderRadius.circular(10),
        ),
        child: Text(t, style: const TextStyle(color: AppColors.white, fontSize: 11.5, fontWeight: FontWeight.w600)),
      );

  @override
  Widget build(BuildContext context) {
    final b = widget.b;
    final s = serviceByKey(b.serviceType);
    final hot = b.priority == 'urgent' || b.priority == 'high';
    return Container(
      padding: const EdgeInsets.all(18),
      decoration: BoxDecoration(color: AppColors.black, borderRadius: BorderRadius.circular(24)),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          Container(
            width: 46,
            height: 46,
            decoration: BoxDecoration(color: AppColors.darkGrey, borderRadius: BorderRadius.circular(14)),
            child: Icon(s.icon, color: AppColors.white),
          ),
          const SizedBox(width: 12),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(s.worker.toUpperCase(),
                  style: const TextStyle(color: AppColors.onDarkMuted, fontSize: 10.5, fontWeight: FontWeight.w800, letterSpacing: 1)),
              const SizedBox(height: 2),
              TierChip(b.id),
              Text(b.title,
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(color: AppColors.white, fontSize: 17, fontWeight: FontWeight.w800, height: 1.2)),
            ]),
          ),
          const SizedBox(width: 10),
        ]),
        const SizedBox(height: 14),
        Row(children: [
          const Icon(Icons.location_on_outlined, size: 17, color: AppColors.onDarkMuted),
          const SizedBox(width: 6),
          Expanded(
              child: Text(b.area ?? '',
                  style: const TextStyle(color: AppColors.white, fontWeight: FontWeight.w600))),
          Text(b.scheduledAt != null ? 'For ${fmtDate(b.scheduledAt)}' : timeAgo(b.createdAt),
              style: const TextStyle(color: AppColors.onDarkMuted, fontSize: 12)),
        ]),
        if (b.issues.isNotEmpty || hot) ...[
          const SizedBox(height: 12),
          Wrap(spacing: 8, runSpacing: 8, children: [
            if (hot) _tag(b.priority.toUpperCase()),
            for (final it in b.issues) _tag(it),
          ]),
        ],
        if (b.description != null && b.description!.isNotEmpty) ...[
          const SizedBox(height: 12),
          Text(b.description!,
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(color: AppColors.onDarkMuted, height: 1.4)),
        ],
        const SizedBox(height: 18),
        Row(children: [
          Expanded(
            flex: 2,
            child: OutlinedButton(
              onPressed: widget.onDecline,
              style: OutlinedButton.styleFrom(
                foregroundColor: AppColors.white,
                side: const BorderSide(color: Color(0x66FFFFFF), width: 1.2),
              ),
              child: const Text('Decline'),
            ),
          ),
          const SizedBox(width: 10),
          Expanded(
            flex: 3,
            child: FilledButton(
              onPressed: widget.onAccept,
              style: FilledButton.styleFrom(backgroundColor: AppColors.white, foregroundColor: AppColors.black),
              child: const Text('Accept job'),
            ),
          ),
        ]),
      ]),
    );
  }
}
