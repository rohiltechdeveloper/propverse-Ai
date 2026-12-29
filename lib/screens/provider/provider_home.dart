import 'package:flutter/material.dart';
import '../../api.dart';
import '../../service_types.dart';
import '../../theme.dart';
import '../../widgets.dart';
import '../profile_screen.dart';
import 'jobs_tab.dart';

class ProviderHome extends StatefulWidget {
  const ProviderHome({super.key});

  @override
  State<ProviderHome> createState() => _ProviderHomeState();
}

class _ProviderHomeState extends State<ProviderHome> {
  int tab = 0;

  @override
  Widget build(BuildContext context) {
    final types = Api.user?['service_type'] as String?;
    return Scaffold(
      appBar: AppBar(
        leadingWidth: 60,
        leading: const Padding(
          padding: EdgeInsets.fromLTRB(16, 10, 6, 10),
          child: AppLogo(size: 32, white: true),
        ),
        title: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(tab == 0 ? 'My Jobs' : 'My Profile',
                style: const TextStyle(fontSize: 17)),
            Text(servicesLabel(types),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(fontSize: 12, color: AppColors.grey)),
          ],
        ),
      ),
      body: IndexedStack(
        index: tab,
        children: const [JobsTab(), ProfileScreen()],
      ),
      bottomNavigationBar: NavigationBar(
        selectedIndex: tab,
        onDestinationSelected: (i) => setState(() => tab = i),
        destinations: const [
          NavigationDestination(
              icon: Icon(Icons.work_outline),
              selectedIcon: Icon(Icons.work),
              label: 'Jobs'),
          NavigationDestination(
              icon: Icon(Icons.person_outline),
              selectedIcon: Icon(Icons.person),
              label: 'Profile'),
        ],
      ),
    );
  }
}
