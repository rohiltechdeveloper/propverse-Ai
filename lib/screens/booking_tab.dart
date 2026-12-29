import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../core/api.dart';
import '../core/geo.dart';
import '../theme.dart';
import '../ui/dark_header.dart';
import '../ui/emergency_card.dart';
import '../ui/notification_bell.dart';
import '../ui/ui_kit.dart';

/// First screen: address + issue, then the backend AI replies.
class BookingTab extends StatefulWidget {
  const BookingTab({super.key});
  @override
  State<BookingTab> createState() => _BookingTabState();
}

class _BookingTabState extends State<BookingTab> {
  final address = TextEditingController();
  final issue = TextEditingController();
  bool busy = false;
  String? error;
  String? result;

  String get _key => 'address_${Api.name}'; // one saved address per user

  @override
  void initState() {
    super.initState();
    SharedPreferences.getInstance().then((p) {
      final saved = p.getString(_key);
      if (mounted && saved != null && address.text.isEmpty) address.text = saved;
    });
  }

  @override
  void dispose() {
    address.dispose();
    issue.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (address.text.trim().length < 5 || issue.text.trim().length < 5) {
      setState(() => error = 'Enter your full address and describe the issue');
      return;
    }
    FocusScope.of(context).unfocus();
    setState(() {
      busy = true;
      error = null;
      result = null;
    });
    Set<int>? before; // booking ids before this submit
    try {
      before = (await Api.myBookings()).map((b) => b.id).toSet();
    } catch (_) {}
    try {
      (await SharedPreferences.getInstance()).setString(_key, address.text.trim());
      final r = await Api.bookWithAI(address.text.trim(), issue.text.trim());
      final text = [
        r['tier'],
        r['immediate_safety_guidance'],
        r['recommended_next_step'],
        if (r['recommended_response_window'] != null)
          'Response time: ${r['recommended_response_window']}',
      ].whereType<String>().where((e) => e.isNotEmpty).join('\n\n');
      if (!mounted) return;
      issue.clear();
      setState(() => result = text.isEmpty ? 'Booking placed.' : text);
    } catch (e) {
      // The booking can be saved even when AI fails. Check before showing an error.
      var saved = false;
      try {
        saved = before != null && (await Api.myBookings()).any((b) => !before!.contains(b.id));
      } catch (_) {}
      if (mounted) {
        if (saved) issue.clear(); // stops a second submit of the same issue
        setState(() {
          if (saved) {
            result = 'Booking saved. AI analysis is pending.';
          } else {
            error = e.toString();
          }
        });
      }
    }
    // Attach GPS to the booking just created, so only nearby technicians see it.
    final old = before;
    if (old != null) {
      try {
        final pos = await currentPosition();
        if (pos != null) {
          for (final b in await Api.myBookings()) {
            if (!old.contains(b.id)) {
              await Api.sendBookingLocation(b.id, pos.latitude, pos.longitude);
            }
          }
        }
      } catch (_) {} // without GPS the job stays visible to all
    }
    if (old != null) {
      try {
        for (final b in await Api.myBookings()) {
          if (!old.contains(b.id)) await Api.notifyTechnicians(b.id);
        }
      } catch (_) {} // the booking is saved even if the push fails
    }
    Api.notify(); // refresh the other tabs
    if (mounted) setState(() => busy = false);
  }

  @override
  Widget build(BuildContext context) {
    return ListView(padding: const EdgeInsets.only(bottom: 24), children: [
      DarkHeader('Hi, ${Api.firstName}', 'Tell us the problem. AI will check it.',
          Icons.auto_awesome, action: const NotificationBell()),
      Padding(
        padding: const EdgeInsets.all(20),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          AppCard(
            child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              const Text('New booking', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 17)),
              const SizedBox(height: 16),
              TextField(
                controller: address,
                minLines: 2,
                maxLines: 3,
                maxLength: 300,
                decoration: const InputDecoration(
                    hintText: 'Address', prefixIcon: Icon(Icons.location_on_outlined)),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: issue,
                minLines: 4,
                maxLines: 8,
                maxLength: 2000,
                decoration: const InputDecoration(hintText: 'Describe the issue'),
              ),
              if (error != null) ...[ErrorBanner(error!), const SizedBox(height: 12)],
              PrimaryButton(label: 'Submit', loading: busy, onPressed: _submit),
            ]),
          ),
          const SizedBox(height: 16),
          const EmergencyCard(),
          if (result != null) ...[
            const SizedBox(height: 16),
            AppCard(
              color: AppColors.lightGrey,
              child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                const IconBadge(Icons.auto_awesome, dark: true),
                const SizedBox(width: 14),
                Expanded(
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    const Text('AI result', style: TextStyle(fontWeight: FontWeight.w800)),
                    const SizedBox(height: 8),
                    Text(result!, style: const TextStyle(height: 1.4)),
                  ]),
                ),
              ]),
            ),
          ],
        ]),
      ),
    ]);
  }
}
