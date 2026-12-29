import 'package:flutter/material.dart';

import '../core/api.dart';
import '../core/models.dart';
import '../theme.dart';
import '../ui/app_shell.dart';
import '../ui/ui_kit.dart';
import 'job_screen.dart';

class EarningsTab extends StatefulWidget {
  const EarningsTab({super.key});
  @override
  State<EarningsTab> createState() => _EarningsTabState();
}

class _EarningsTabState extends State<EarningsTab> {
  Earnings? e;
  String? error;
  int range = 0; // 0 today, 1 week, 2 month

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

  Future<void> _load() async {
    try {
      final r = await Api.earnings();
      if (!mounted) return;
      setState(() {
        e = r;
        error = null;
      });
    } catch (x) {
      if (mounted && e == null) setState(() => error = x.toString());
    }
  }

  Widget _stat(String label, String value, String sub, IconData icon) => Expanded(
        child: Container(
          padding: const EdgeInsets.all(14),
          decoration: BoxDecoration(color: AppColors.lightGrey, borderRadius: BorderRadius.circular(18)),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Icon(icon, size: 19, color: AppColors.darkGrey),
            const SizedBox(height: 10),
            Text(value, style: const TextStyle(fontSize: 20, fontWeight: FontWeight.w800)),
            const SizedBox(height: 2),
            Text(label, style: const TextStyle(color: AppColors.grey, fontSize: 12)),
            if (sub.isNotEmpty) Text(sub, style: const TextStyle(color: AppColors.grey, fontSize: 11)),
          ]),
        ),
      );

  @override
  Widget build(BuildContext context) {
    final r = e;
    final cur = r == null ? null : [r.today, r.week, r.month][range];
    return Scaffold(
      appBar: AppBar(title: const Text('Earnings')),
      body: r == null
          ? Center(
              child: error != null
                  ? Padding(
                      padding: const EdgeInsets.all(24),
                      child: Column(mainAxisSize: MainAxisSize.min, children: [
                        Text(error!, textAlign: TextAlign.center),
                        const SizedBox(height: 12),
                        SizedBox(width: 140, child: OutlinedButton(onPressed: _load, child: const Text('Retry'))),
                      ]))
                  : const CircularProgressIndicator())
          : RefreshIndicator(
              onRefresh: _load,
              child: ListView(
                physics: const AlwaysScrollableScrollPhysics(),
                padding: const EdgeInsets.fromLTRB(20, 4, 20, 28),
                children: [
                  Container(
                    padding: const EdgeInsets.all(4),
                    decoration: BoxDecoration(color: AppColors.lightGrey, borderRadius: BorderRadius.circular(14)),
                    child: Row(children: [
                      for (var i = 0; i < 3; i++)
                        Expanded(
                          child: GestureDetector(
                            onTap: () => setState(() => range = i),
                            child: AnimatedContainer(
                              duration: const Duration(milliseconds: 180),
                              padding: const EdgeInsets.symmetric(vertical: 11),
                              alignment: Alignment.center,
                              decoration: BoxDecoration(
                                color: range == i ? AppColors.black : Colors.transparent,
                                borderRadius: BorderRadius.circular(11),
                              ),
                              child: Text(['Today', 'This week', 'This month'][i],
                                  style: TextStyle(
                                      fontWeight: FontWeight.w800,
                                      fontSize: 13,
                                      color: range == i ? AppColors.white : AppColors.darkGrey)),
                            ),
                          ),
                        ),
                    ]),
                  ),
                  const SizedBox(height: 16),
                  Container(
                    padding: const EdgeInsets.all(24),
                    decoration: BoxDecoration(color: AppColors.black, borderRadius: BorderRadius.circular(26)),
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      Text(['TODAY', 'LAST 7 DAYS', 'THIS MONTH'][range],
                          style: const TextStyle(color: AppColors.onDarkMuted, fontSize: 11, fontWeight: FontWeight.w800, letterSpacing: 1.2)),
                      const SizedBox(height: 8),
                      Text(money((cur!['amount'] as num)),
                          style: const TextStyle(color: AppColors.white, fontSize: 40, fontWeight: FontWeight.w800, letterSpacing: -1)),
                      const SizedBox(height: 4),
                      Text('${cur['jobs']} ${cur['jobs'] == 1 ? 'job' : 'jobs'} completed',
                          style: const TextStyle(color: AppColors.onDarkMuted)),
                    ]),
                  ),
                  const SizedBox(height: 14),
                  Row(children: [
                    _stat('Rating', r.avgRating == null ? '-' : '${r.avgRating} ★', '${r.ratingCount} ratings', Icons.star_outline_rounded),
                    const SizedBox(width: 10),
                    _stat('Acceptance', r.acceptanceRate == null ? '-' : '${r.acceptanceRate}%', 'of job offers', Icons.thumb_up_outlined),
                    const SizedBox(width: 10),
                    _stat('Completed', '${r.completedTotal}', 'all time', Icons.task_alt_rounded),
                  ]),
                  if (r.unpaid > 0) ...[
                    const SizedBox(height: 14),
                    AppCard(
                      color: AppColors.lightGrey,
                      child: Row(children: [
                        const Icon(Icons.hourglass_bottom_rounded, color: AppColors.darkGrey),
                        const SizedBox(width: 12),
                        Expanded(
                            child: Text('${money(r.unpaid)} still to be paid by customers',
                                style: const TextStyle(fontWeight: FontWeight.w700))),
                      ]),
                    ),
                  ],
                  const SizedBox(height: 14),
                  AppCard(
                    onTap: () => AppShell.tab.value = 2,
                    child: Row(children: [
                      const IconBadge(Icons.account_balance_wallet_outlined),
                      const SizedBox(width: 14),
                      Expanded(
                        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                          const Text('Payout UPI id', style: TextStyle(color: AppColors.grey, fontSize: 12)),
                          const SizedBox(height: 2),
                          Text(r.upiId ?? 'Not added yet',
                              style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 15)),
                        ]),
                      ),
                      const Icon(Icons.chevron_right_rounded, color: AppColors.grey),
                    ]),
                  ),
                  const SizedBox(height: 26),
                  const SectionHeader('Completed jobs'),
                  if (r.history.isEmpty)
                    const SizedBox(
                      height: 240,
                      child: EmptyState(
                          icon: Icons.receipt_long_outlined,
                          title: 'No completed jobs yet',
                          subtitle: 'Go online from the Work tab to get your first job.'),
                    )
                  else
                    for (final h in r.history)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 10),
                        child: AppCard(
                          onTap: () async {
                            await Navigator.push(context, MaterialPageRoute(builder: (_) => JobScreen(id: h['id'] as int)));
                            _load();
                          },
                          child: Row(children: [
                            IconBadge(serviceByKey(h['service_type'].toString()).icon),
                            const SizedBox(width: 14),
                            Expanded(
                              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                                Text(h['title'].toString(),
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 15)),
                                const SizedBox(height: 3),
                                Text(fmtDate(DateTime.tryParse(h['completed_at']?.toString() ?? '')?.toLocal()),
                                    style: const TextStyle(color: AppColors.grey, fontSize: 12)),
                              ]),
                            ),
                            Column(crossAxisAlignment: CrossAxisAlignment.end, children: [
                              Text(money(h['price'] as num), style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 15)),
                              const SizedBox(height: 4),
                              Text(h['paid'] == true ? 'Paid' : 'Unpaid',
                                  style: TextStyle(
                                      fontSize: 11.5,
                                      fontWeight: FontWeight.w700,
                                      color: h['paid'] == true ? AppColors.black : AppColors.grey)),
                            ]),
                          ]),
                        ),
                      ),
                ],
              ),
            ),
    );
  }
}
