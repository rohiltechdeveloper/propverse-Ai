import 'package:flutter/material.dart';

import 'core/api.dart';
import 'push.dart';
import 'screens/home_screen.dart';
import 'screens/login_screen.dart';
import 'screens/splash_screen.dart';
import 'theme.dart';

final navKey = GlobalKey<NavigatorState>();

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  // Token expired -> back to login automatically.
  Api.onUnauthorized = () => navKey.currentState?.pushAndRemoveUntil(
      MaterialPageRoute(builder: (_) => const LoginScreen()), (_) => false);
  runApp(const PropverseApp());
  startPush(navKey);
}

class PropverseApp extends StatefulWidget {
  const PropverseApp({super.key});
  @override
  State<PropverseApp> createState() => _PropverseAppState();
}

class _PropverseAppState extends State<PropverseApp> {
  // Check saved login + show the splash for a moment (branding).
  late final Future<bool> boot = Future.wait<bool>([
    Api.restore(),
    Future.delayed(const Duration(milliseconds: 1100), () => true),
  ]).then((r) => r.first);

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Propverse',
      navigatorKey: navKey,
      debugShowCheckedModeBanner: false,
      theme: appTheme,
      home: FutureBuilder<bool>(
        future: boot,
        builder: (context, snap) {
          if (snap.connectionState != ConnectionState.done) return const SplashScreen();
          return snap.data == true ? const HomeScreen() : const LoginScreen();
        },
      ),
    );
  }
}