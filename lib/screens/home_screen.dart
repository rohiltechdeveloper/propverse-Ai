import 'package:flutter/material.dart';

import '../ui/app_shell.dart';
import '../ui/rating_prompt.dart';
import 'booking_tab.dart';
import 'profile_tab.dart';
import 'tenant_services_tab.dart';

/// Tenant app frame. Bookings opens first; there is no Home tab.
class HomeScreen extends StatelessWidget {
  const HomeScreen({super.key});

  @override
  Widget build(BuildContext context) {
    return const RatingWatcher(
        child: AppShell(tabs: [
      NavTab(Icons.receipt_long_outlined, Icons.receipt_long_rounded, 'Booking', BookingTab()),
      NavTab(Icons.auto_awesome_outlined, Icons.auto_awesome, 'Services', TenantServicesTab()),
      NavTab(Icons.person_outline_rounded, Icons.person_rounded, 'Profile', ProfileTab()),
    ]));
  }
}