import 'package:flutter/material.dart';

import '../core/api.dart';
import 'home_screen.dart';
import 'login_screen.dart';
import 'pending_screen.dart';
import 'signup_flow.dart';

/// login -> (registration steps if the application is not submitted) -> review -> home
Widget entryScreen() {
  if (Api.token == null) return const LoginScreen();
  final p = Api.profile;
  if (p == null || !p.complete) return const SignupFlow();
  if (!p.approved) return const PendingScreen();
  return const HomeScreen();
}

void goToEntry(BuildContext context) {
  Navigator.pushAndRemoveUntil(context, MaterialPageRoute(builder: (_) => entryScreen()), (_) => false);
}
