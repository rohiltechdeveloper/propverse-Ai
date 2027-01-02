import 'package:flutter/material.dart';

import 'core/api.dart';
import 'header.dart';
import 'screens/dashboard.dart';
import 'screens/post_property_screen.dart';
import 'theme.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  final signedIn = await Api.restore();
  runApp(MaterialApp(
    title: 'Propverse Broker',
    debugShowCheckedModeBanner: false,
    theme: appTheme,
    home: signedIn ? const Home() : const Login(),
  ));
}

class Login extends StatefulWidget {
  const Login({super.key});
  @override
  State<Login> createState() => _LoginState();
}

class _LoginState extends State<Login> {
  final c = List.generate(4, (_) => TextEditingController()); // name, phone, email, password
  bool signup = false, busy = false;

  Future<void> _go() async {
    final v = c.map((e) => e.text.trim()).toList();
    setState(() => busy = true);
    try {
      if (signup) await Api.register(v[0], v[1], v[2], c[3].text);
      await Api.login(v[2], c[3].text);
      if (mounted) {
        Navigator.pushReplacement(context, MaterialPageRoute(builder: (_) => const Home()));
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
        setState(() => busy = false);
      }
    }
  }

  Widget _box(int i, String label) => Padding(
        padding: const EdgeInsets.only(top: 12),
        child: TextField(
          controller: c[i],
          obscureText: i == 3,
          decoration: InputDecoration(hintText: label),
        ),
      );

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: Center(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(24),
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 400),
            child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              const CircleAvatar(
                  radius: 44,
                  backgroundColor: AppColors.black,
                  child: Icon(Icons.handshake, size: 44, color: AppColors.white)),
              const SizedBox(height: 16),
              const Text('Propverse Broker',
                  textAlign: TextAlign.center,
                  style: TextStyle(fontSize: 26, fontWeight: FontWeight.bold)),
              if (signup) _box(0, 'Name'),
              if (signup) _box(1, 'Phone'),
              _box(2, 'Email'),
              _box(3, signup ? 'Password (min 8)' : 'Password'),
              const SizedBox(height: 16),
              FilledButton(
                  onPressed: busy ? null : _go, child: Text(signup ? 'Create account' : 'Login')),
              TextButton(
                  onPressed: () => setState(() => signup = !signup),
                  child: Text(signup ? 'I have an account' : 'New broker? Register')),
            ]),
          ),
        ),
      ),
    );
  }
}

class Home extends StatefulWidget {
  const Home({super.key});
  @override
  State<Home> createState() => _HomeState();
}

class _HomeState extends State<Home> {
  int tab = 0;

  Future<void> _logout() async {
    await Api.logout();
    if (mounted) {
      Navigator.pushAndRemoveUntil(
          context, MaterialPageRoute(builder: (_) => const Login()), (_) => false);
    }
  }

  Widget _profile() => Column(children: [
        DarkHeader('${Api.user['name']}', 'Broker account', icon: Icons.person),
        Padding(
          padding: const EdgeInsets.all(20),
          child: Column(children: [
            ListTile(leading: const Icon(Icons.mail_outline), title: Text('${Api.user['email']}')),
            ListTile(
                leading: const Icon(Icons.phone_outlined),
                title: Text('${Api.user['phone'] ?? '-'}')),
            const SizedBox(height: 16),
            OutlinedButton.icon(
                onPressed: _logout, icon: const Icon(Icons.logout), label: const Text('Logout')),
          ]),
        ),
      ]);

  @override
  Widget build(BuildContext context) {
    const items = [
      ('Home', Icons.home_outlined),
      ('My properties', Icons.home_work_outlined),
      ('Messages', Icons.chat_bubble_outline),
      ('Profile', Icons.person_outline),
    ];
    return Scaffold(
      body: switch (tab) {
        1 => const MarketplaceScreen(onlyMine: true),
        3 => _profile(),
        _ => Dashboard(
            key: ValueKey(tab), leadsOnly: tab == 2, go: (i) => setState(() => tab = i)),
      },
      bottomNavigationBar: SafeArea(
        child: Container(
          margin: const EdgeInsets.fromLTRB(16, 4, 16, 12),
          padding: const EdgeInsets.all(8),
          decoration: BoxDecoration(
              color: AppColors.black, borderRadius: BorderRadius.circular(30)),
          child: Row(children: [
            for (final (i, (label, icon)) in items.indexed)
              Expanded(
                child: InkWell(
                  onTap: () => setState(() => tab = i),
                  child: Container(
                    padding: const EdgeInsets.symmetric(vertical: 8),
                    decoration: BoxDecoration(
                        color: tab == i ? AppColors.white : Colors.transparent,
                        borderRadius: BorderRadius.circular(22)),
                    child: Column(mainAxisSize: MainAxisSize.min, children: [
                      Icon(icon, color: tab == i ? AppColors.black : AppColors.onDarkMuted),
                      Text(label,
                          style: TextStyle(
                              fontSize: 11,
                              fontWeight: FontWeight.w700,
                              color: tab == i ? AppColors.black : AppColors.onDarkMuted)),
                    ]),
                  ),
                ),
              ),
          ]),
        ),
      ),
    );
  }
}
