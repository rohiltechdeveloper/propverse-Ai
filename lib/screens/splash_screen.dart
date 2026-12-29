import 'package:flutter/material.dart';

import '../theme.dart';
import '../ui/ui_kit.dart';

class SplashScreen extends StatelessWidget {
  const SplashScreen({super.key});

  @override
  Widget build(BuildContext context) {
    return const Scaffold(
      backgroundColor: AppColors.black,
      body: Center(
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          AppLogo(size: 140, onDark: true),
          SizedBox(height: 22),
          Text('Propverse Services',
              style: TextStyle(color: AppColors.white, fontSize: 28, fontWeight: FontWeight.w800, letterSpacing: -.6)),
          SizedBox(height: 6),
          Text('Earn doing what you do best', style: TextStyle(color: AppColors.onDarkMuted)),
          SizedBox(height: 40),
          SizedBox(
            width: 24,
            height: 24,
            child: CircularProgressIndicator(strokeWidth: 2.4, color: AppColors.white),
          ),
        ]),
      ),
    );
  }
}
