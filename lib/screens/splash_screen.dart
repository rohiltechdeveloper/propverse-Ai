import 'package:flutter/material.dart';

import '../theme.dart';
import '../ui/ui_kit.dart';

class SplashScreen extends StatelessWidget {
  const SplashScreen({super.key});

  @override
  Widget build(BuildContext context) {
    return const Scaffold(
      backgroundColor: AppColors.white,
      body: Center(
        child: SingleChildScrollView(
          child: Column(mainAxisSize: MainAxisSize.min, children: [
          AppLogo(size: 150),
          SizedBox(height: 22),
          Text('Propverse',
              style: TextStyle(fontSize: 28, fontWeight: FontWeight.w800, letterSpacing: -.6)),
          SizedBox(height: 6),
          Text('Trusted home services, on demand',
              style: TextStyle(color: AppColors.grey)),
          SizedBox(height: 40),
          SizedBox(
            width: 24,
            height: 24,
            child: CircularProgressIndicator(strokeWidth: 2.4),
          ),
        ]),
        ),
      ),
    );
  }
}