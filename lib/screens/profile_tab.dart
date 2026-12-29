import 'package:flutter/material.dart';

import '../core/api.dart';
import '../core/models.dart';
import '../theme.dart';
import '../ui/ui_kit.dart';
import 'booking_detail_screen.dart';
import 'login_screen.dart';

class ProfileTab extends StatefulWidget {
  const ProfileTab({super.key});
  @override
  State<ProfileTab> createState() => _ProfileTabState();
}

class _ProfileTabState extends State<ProfileTab> {
  List<Booking> items = [];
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

  Future<void> _load() async {
    try {
      final r = await Api.myBookings();
      if (mounted) {
        setState(() {
          items = r;
          error = null;
        });
      }
    } catch (e) {
      if (mounted) setState(() => error = e.toString());
    }
  }

  Future<void> _open(Booking b) async {
    await Navigator.push(context,
        MaterialPageRoute(builder: (_) => BookingDetailScreen(id: b.id)));
    _load();
  }

  Future<void> _logout() async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('Log out?'),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(c, false),
              child: const Text('No')),
          TextButton(
              onPressed: () => Navigator.pop(c, true),
              child: const Text('Log out')),
        ],
      ),
    );
    if (ok != true) return;
    await Api.logout();
    if (!mounted) return;
    Navigator.of(context, rootNavigator: true).pushAndRemoveUntil(
        MaterialPageRoute(builder: (_) => const LoginScreen()), (_) => false);
  }

  Widget _stat(String value, String label) => Expanded(
        child: Column(children: [
          Text(value,
              style: const TextStyle(
                  color: AppColors.white,
                  fontSize: 22,
                  fontWeight: FontWeight.w800)),
          Text(label,
              style: const TextStyle(
                  color: AppColors.onDarkMuted, fontSize: 12)),
        ]),
      );

  Widget _header() {
    final done = items.where((b) => b.status == 'completed').length;
    final active = items.where((b) => b.isActive).length;
    final name = Api.name;
    return Container(
      padding: const EdgeInsets.all(20),
      decoration: BoxDecoration(
          color: AppColors.black, borderRadius: BorderRadius.circular(28)),
      child: Column(children: [
        CircleAvatar(
          radius: 40,
          backgroundColor: AppColors.white,
          child: Text(name.isEmpty ? '?' : name[0].toUpperCase(),
              style: const TextStyle(
                  color: AppColors.black,
                  fontSize: 30,
                  fontWeight: FontWeight.w800)),
        ),
        const SizedBox(height: 12),
        Text(name,
            style: const TextStyle(
                color: AppColors.white,
                fontSize: 21,
                fontWeight: FontWeight.w800)),
        Text(Api.email,
            style: const TextStyle(color: AppColors.onDarkMuted, fontSize: 13)),
        const Divider(height: 32, color: AppColors.darkGrey),
        Row(children: [
          _stat('${items.length}', 'Bookings'),
          _stat('$active', 'Active'),
          _stat('$done', 'Completed'),
        ]),
      ]),
    );
  }

  Widget _bookingCard(Booking b, {required bool rated}) {
    final s = serviceByKey(b.serviceType);
    final who = b.technician?['name']?.toString() ?? '';
    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: AppCard(
        onTap: () => _open(b),
        child: Row(children: [
          IconBadge(s.icon, size: 44),
          const SizedBox(width: 14),
          Expanded(
            child:
                Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(s.label,
                  style: const TextStyle(fontWeight: FontWeight.w800)),
              if (who.isNotEmpty)
                Text(who,
                    style: const TextStyle(
                        color: AppColors.grey, fontSize: 12.5)),
              if (rated) ...[
                Row(children: [
                  for (var i = 1; i <= 5; i++)
                    Icon(
                        i <= b.rating!
                            ? Icons.star_rounded
                            : Icons.star_outline_rounded,
                        size: 17),
                ]),
                if ((b.review ?? '').isNotEmpty)
                  Text(b.review!, style: const TextStyle(fontSize: 13)),
              ],
            ]),
          ),
          if (!rated)
            const Text('Give feedback',
                style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w800)),
          const Icon(Icons.chevron_right_rounded, color: AppColors.grey),
        ]),
      ),
    );
  }

  Widget _detail(IconData icon, String label, String value) => ListTile(
        leading: Icon(icon, color: AppColors.grey),
        title: Text(label,
            style: const TextStyle(color: AppColors.grey, fontSize: 12)),
        subtitle: Text(value.isEmpty ? '-' : value,
            style: const TextStyle(
                color: AppColors.black, fontWeight: FontWeight.w700)),
      );

  @override
  Widget build(BuildContext context) {
    final toRate = items
        .where((b) => b.status == 'completed' && b.rating == null)
        .toList();
    final rated = items.where((b) => b.rating != null).toList();
    return SafeArea(
      bottom: false,
      child: RefreshIndicator(
        onRefresh: _load,
        child: ListView(
          physics: const AlwaysScrollableScrollPhysics(),
          padding: const EdgeInsets.fromLTRB(20, 16, 20, 130),
          children: [
            _header(),
            const SizedBox(height: 24),
            if (error != null) ...[
              ErrorBanner(error!),
              const SizedBox(height: 16),
            ],
            if (toRate.isNotEmpty) ...[
              const SectionHeader('Waiting for your feedback'),
              for (final b in toRate) _bookingCard(b, rated: false),
              const SizedBox(height: 14),
            ],
            const SectionHeader('My feedback'),
            if (rated.isEmpty)
              const AppCard(
                  child: Text(
                      'After a job is completed you can rate the professional here.',
                      style: TextStyle(color: AppColors.grey)))
            else
              for (final b in rated) _bookingCard(b, rated: true),
            const SizedBox(height: 24),
            const SectionHeader('Account details'),
            AppCard(
              padding: EdgeInsets.zero,
              child: Column(children: [
                _detail(Icons.person_outline, 'Name', Api.name),
                _detail(Icons.mail_outline, 'Email', Api.email),
                _detail(Icons.phone_outlined, 'Phone', Api.phone),
              ]),
            ),
            const SizedBox(height: 20),
            OutlinedButton.icon(
                onPressed: _logout,
                icon: const Icon(Icons.logout),
                label: const Text('Log out')),
            const SizedBox(height: 28),
            const Center(child: AppLogo(size: 40)),
            const SizedBox(height: 8),
            const Center(
              child: Text('Developed By Rohil Technologies',
                  style: TextStyle(
                      color: AppColors.grey,
                      fontSize: 12.5,
                      fontWeight: FontWeight.w700)),
            ),
          ],
        ),
      ),
    );
  }
}