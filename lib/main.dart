import 'package:flutter/material.dart';

import 'core/api.dart';
import 'screens/gate.dart';
import 'screens/login_screen.dart';
import 'screens/splash_screen.dart';
import 'theme.dart';

final navKey = GlobalKey<NavigatorState>();

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  Api.onUnauthorized = () => navKey.currentState?.pushAndRemoveUntil(
      MaterialPageRoute(builder: (_) => const LoginScreen()), (_) => false);
  runApp(const ProApp());
}

class ProApp extends StatefulWidget {
  const ProApp({super.key});
  @override
  State<ProApp> createState() => _ProAppState();
}

class _ProAppState extends State<ProApp> {
  late final Future<bool> boot = Future.wait<bool>([
    Api.restore(),
    Future.delayed(const Duration(milliseconds: 1100), () => true),
  ]).then((r) => r.first);

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Propverse Services',
      navigatorKey: navKey,
      debugShowCheckedModeBanner: false,
      theme: appTheme,
      home: FutureBuilder<bool>(
        future: boot,
        builder: (context, snap) {
          if (snap.connectionState != ConnectionState.done) return const SplashScreen();
          return snap.data == true ? entryScreen() : const LoginScreen();
        },
      ),
    );
  }
}
