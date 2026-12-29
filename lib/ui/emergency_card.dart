import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

import '../theme.dart';
import 'ui_kit.dart';

/// UAE emergency numbers. Tapping opens the phone dialer.
class EmergencyCard extends StatelessWidget {
  const EmergencyCard({super.key});

  Future<void> _call(BuildContext context, String number) async {
    var ok = false;
    try {
      ok = await launchUrl(Uri(scheme: 'tel', path: number));
    } catch (_) {}
    if (!ok && context.mounted) showSnack(context, 'Please dial $number on your phone');
  }

  @override
  Widget build(BuildContext context) {
    return AppCard(
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        const Text('Emergency (UAE)', style: TextStyle(fontWeight: FontWeight.w800)),
        const Text('Fire, gas, injury or danger? Call now.',
            style: TextStyle(color: AppColors.grey)),
        const SizedBox(height: 10),
        Wrap(spacing: 8, runSpacing: 8, children: [
          for (final e in const [
            ('Police', '999'),
            ('Ambulance', '998'),
            ('Fire', '997'),
            ('DEWA', '991'),
          ])
            ActionChip(
              avatar: const Icon(Icons.call, size: 16),
              label: Text('${e.$1} ${e.$2}'),
              onPressed: () => _call(context, e.$2),
            ),
        ]),
      ]),
    );
  }
}
