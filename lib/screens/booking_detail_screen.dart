import 'package:flutter/material.dart';

  import '../core/api.dart';
  import '../core/models.dart';
  import '../theme.dart';
  import '../ui/ui_kit.dart';
  import 'recommended_technicians.dart';

  class BookingDetailScreen extends StatefulWidget {
    final int id;
    const BookingDetailScreen({super.key, required this.id});

    @override
    State<BookingDetailScreen> createState() => _BookingDetailScreenState();
  }

  class _BookingDetailScreenState extends State<BookingDetailScreen> {
    Booking? b;
  Map<String, dynamic>? ai; // AI workflow, null if not analysed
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
      try {
        final w = await Api.workflow(widget.id);
        if (mounted) setState(() => ai = w);
      } catch (_) {} // the booking still shows without AI details
      } catch (e) {
        if (mounted) setState(() => error = e.toString());
      }
    }

    Future<void> _do(Future<Booking> Function() f, String done) async {
      setState(() => busy = true);
      try {
        final r = await f();
        Api.notify();
        if (!mounted) return;
        setState(() => b = r);
        showSnack(context, done);
      } catch (e) {
        if (mounted) showSnack(context, e.toString());
      }
      if (mounted) setState(() => busy = false);
    }

    Future<void> _cancel() async {
      final ok = await showDialog<bool>(
        context: context,
        builder: (c) => AlertDialog(
          title: const Text('Cancel booking?'),
          content: const Text('The professional will be notified. This cannot be undone.'),
          actions: [
            TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Keep it')),
            TextButton(onPressed: () => Navigator.pop(c, true), child: const Text('Yes, cancel')),
          ],
        ),
      );
      if (ok == true) _do(() => Api.cancel(widget.id), 'Booking cancelled');
    }

    Future<void> _pay() async {
      final method = await showModalBottomSheet<String>(
        context: context,
        showDragHandle: true,
        builder: (c) => SafeArea(
          child: Padding(
            padding: const EdgeInsets.fromLTRB(20, 0, 20, 14),
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              const Align(
                  alignment: Alignment.centerLeft,
                  child: Text('Choose payment method',
                      style: TextStyle(fontWeight: FontWeight.w800, fontSize: 18))),
              const SizedBox(height: 12),
              for (final m in const [
                ['cash', 'Cash', 'Pay the professional directly', Icons.payments_outlined],
                ['upi', 'UPI', 'GPay, PhonePe, Paytm', Icons.qr_code_2_rounded],
                ['card', 'Card', 'Debit or credit card', Icons.credit_card_rounded],
              ])
                Padding(
                  padding: const EdgeInsets.only(top: 8),
                  child: AppCard(
                    onTap: () => Navigator.pop(c, m[0] as String),
                    child: Row(children: [
                      IconBadge(m[3] as IconData, size: 42),
                      const SizedBox(width: 14),
                      Expanded(
                        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                          Text(m[1] as String, style: const TextStyle(fontWeight: FontWeight.w800)),
                          Text(m[2] as String,
                              style: const TextStyle(color: AppColors.grey, fontSize: 12.5)),
                        ]),
                      ),
                      const Icon(Icons.chevron_right_rounded, color: AppColors.grey),
                    ]),
                  ),
                ),
            ]),
          ),
        ),
      );
      if (method != null) _do(() => Api.pay(widget.id, method), 'Payment recorded');
    }

    Future<void> _rate() async {
      int stars = 5;
      final ctrl = TextEditingController();
      final ok = await showDialog<bool>(
        context: context,
        builder: (c) => StatefulBuilder(
          builder: (c, set) => AlertDialog(
            title: const Text('How was the service?'),
            content: Column(mainAxisSize: MainAxisSize.min, children: [
              Row(mainAxisAlignment: MainAxisAlignment.center, children: [
                for (var i = 1; i <= 5; i++)
                  GestureDetector(
                    onTap: () => set(() => stars = i),
                    child: Padding(
                      padding: const EdgeInsets.symmetric(horizontal: 3),
                      child: Icon(i <= stars ? Icons.star_rounded : Icons.star_outline_rounded, size: 38),
                    ),
                  ),
              ]),
              const SizedBox(height: 14),
              TextField(
                  controller: ctrl,
                  maxLines: 3,
                  decoration: const InputDecoration(hintText: 'Write a review (optional)')),
            ]),
            actions: [
              TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
              TextButton(onPressed: () => Navigator.pop(c, true), child: const Text('Submit')),
            ],
          ),
        ),
      );
      if (ok == true) {
        final r = ctrl.text.trim();
        _do(() => Api.rate(widget.id, stars, r.isEmpty ? null : r), 'Thanks for rating!');
      }
    }

    Future<void> _approve(String decision) async {
    setState(() => busy = true);
    try {
      await Api.tenantApproval(widget.id, decision);
      Api.notify();
      await _load();
    } catch (e) {
      if (mounted) showSnack(context, e.toString());
    }
    if (mounted) setState(() => busy = false);
  }

  Widget _aiCard() {
    final w = ai;
    String words(String key) => (w?[key]?.toString() ?? '').replaceAll('_', ' ');
    return AppCard(
      color: AppColors.lightGrey,
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        const Row(children: [
          Icon(Icons.auto_awesome, size: 20),
          SizedBox(width: 10),
          Text('AI analysis', style: TextStyle(fontWeight: FontWeight.w800)),
        ]),
        if (w == null || w['tier'] == null)
          const Padding(padding: EdgeInsets.only(top: 8), child: Text('Not analysed yet.'))
        else ...[
          _info(Icons.speed_rounded, 'Tier', words('tier')),
          if (w['tenant_approval_required'] == true)
            _info(Icons.person_outline, 'Your approval', words('tenant_approval_status')),
          if (w['owner_approval_required'] == true)
            _info(Icons.verified_user_outlined, 'Owner approval', words('owner_approval_status')),
          _info(Icons.engineering_outlined, 'Technician', words('technician_acceptance_status')),
          if (w['tenant_approval_required'] == true && w['tenant_approval_status'] == 'pending')
            Row(children: [
              TextButton(
                  onPressed: busy ? null : () => _approve('approved'), child: const Text('Approve')),
              TextButton(
                  onPressed: busy ? null : () => _approve('rejected'), child: const Text('Reject')),
            ]),
        ],
      ]),
    );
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
              Text(value, style: const TextStyle(fontWeight: FontWeight.w600, height: 1.3)),
            ]),
          ),
        ]),
      );
    }

    Widget? _actions(Booking bk) {
      final w = <Widget>[];
      if (bk.status == 'completed' && !bk.isPaid) {
        w.add(FilledButton(
            onPressed: busy ? null : _pay, child: Text('Pay ₹${bk.price?.toStringAsFixed(0) ?? ''}')));
      }
      if (bk.status == 'completed' && bk.rating == null) {
        w.add(OutlinedButton(onPressed: busy ? null : _rate, child: const Text('Rate service')));
      }
      if (bk.status == 'pending' || bk.status == 'accepted') {
        w.add(OutlinedButton(onPressed: busy ? null : _cancel, child: const Text('Cancel booking')));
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
        appBar: AppBar(title: const Text('Booking details')),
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
                    _aiCard(),
                    if (bk.status == 'pending') RecommendedTechnicians(bk.id),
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
                                      : 'This booking was cancelled.',
                                  style: const TextStyle(fontWeight: FontWeight.w600))),
                        ]),
                      )
                    else
                      AppCard(child: _Timeline(bk.status)),
                    const SizedBox(height: 16),
                    AppCard(
                      child: Column(children: [
                        _info(Icons.build_outlined, 'Service', serviceByKey(bk.serviceType).label),
                        _info(Icons.list_alt_rounded, 'Problems', bk.issues.join('  •  ')),
        _info(Icons.notes_rounded, 'Details', bk.description),
                        _info(Icons.location_on_outlined, 'Address', bk.address),
                        _info(Icons.flag_outlined, 'Priority',
                            bk.priority[0].toUpperCase() + bk.priority.substring(1)),
                        _info(Icons.event_outlined, 'Preferred time',
                            bk.scheduledAt == null ? null : fmtDate(bk.scheduledAt)),
                        _info(Icons.schedule_rounded, 'Booked on', fmtDate(bk.createdAt)),
                      ]),
                    ),
                    const SizedBox(height: 16),
                    AppCard(
                      child: bk.technician == null
                          ? const Row(children: [
                              IconBadge(Icons.hourglass_top_rounded, size: 44),
                              SizedBox(width: 14),
                              Expanded(
                                child: Text('Waiting for a professional to accept your request.',
                                    style: TextStyle(fontWeight: FontWeight.w600, height: 1.35)),
                              ),
                            ])
                          : Row(children: [
                              CircleAvatar(
                                radius: 22,
                                backgroundColor: AppColors.black,
                                child: Text(
                                    (bk.technician!['name']?.toString() ?? '?').characters.first.toUpperCase(),
                                    style: const TextStyle(color: AppColors.white, fontWeight: FontWeight.w800)),
                              ),
                              const SizedBox(width: 14),
                              Expanded(
                                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                                  const Text('YOUR PROFESSIONAL',
                                      style: TextStyle(
                                          fontSize: 10.5,
                                          fontWeight: FontWeight.w800,
                                          letterSpacing: 1,
                                          color: AppColors.grey)),
                                  const SizedBox(height: 2),
                                  Text(bk.technician!['name']?.toString() ?? '',
                                      style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 16)),
                                  if (bk.technician!['phone'] != null)
                                    SelectableText(bk.technician!['phone'].toString(),
                                        style: const TextStyle(color: AppColors.grey)),
                                ]),
                              ),
                            ]),
                    ),
                    if (bk.price != null) ...[
                      const SizedBox(height: 16),
                      AppCard(
                        child: Row(children: [
                          Expanded(
                            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                              const Text('Total amount', style: TextStyle(color: AppColors.grey, fontSize: 12)),
                              const SizedBox(height: 2),
                              Text('₹${bk.price!.toStringAsFixed(2)}',
                                  style: const TextStyle(fontSize: 24, fontWeight: FontWeight.w800, letterSpacing: -.5)),
                            ]),
                          ),
                          Container(
                            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 7),
                            decoration: BoxDecoration(
                              color: bk.isPaid ? AppColors.black : AppColors.lightGrey,
                              borderRadius: BorderRadius.circular(20),
                            ),
                            child: Text(bk.isPaid ? 'Paid • ${bk.paymentMethod}' : 'Unpaid',
                                style: TextStyle(
                                    fontWeight: FontWeight.w800,
                                    fontSize: 12.5,
                                    color: bk.isPaid ? AppColors.white : AppColors.darkGrey)),
                          ),
                        ]),
                      ),
                    ],
                    if (bk.rating != null) ...[
                      const SizedBox(height: 16),
                      AppCard(
                        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                          const Text('Your rating', style: TextStyle(color: AppColors.grey, fontSize: 12)),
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
          Text('${s.label}  •  Booking #${b.id}',
              style: const TextStyle(color: AppColors.onDarkMuted, fontSize: 13)),
        ]),
      );
    }
  }

  class _Timeline extends StatelessWidget {
    final String status;
    const _Timeline(this.status);

    @override
    Widget build(BuildContext context) {
      const steps = ['Booking placed', 'Professional assigned', 'Work in progress', 'Completed'];
      final cur = const {'pending': 0, 'accepted': 1, 'in_progress': 2, 'completed': 3}[status] ?? 0;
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