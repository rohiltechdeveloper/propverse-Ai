import 'package:flutter/material.dart';

import '../ui/app_shell.dart';
import 'account_tab.dart';
import 'drive_tab.dart';
import 'photos_tab.dart';

class HomeScreen extends StatelessWidget {
  const HomeScreen({super.key});

  @override
  Widget build(BuildContext context) {
    return const AppShell(tabs: [
      NavTab(Icons.power_settings_new_rounded, Icons.power_settings_new_rounded, 'Work', DriveTab()),
      NavTab(Icons.photo_camera_outlined, Icons.photo_camera_rounded, 'Photos', PhotosTab()),
      NavTab(Icons.person_outline_rounded, Icons.person_rounded, 'Account', AccountTab()),
    ]);
  }
}
