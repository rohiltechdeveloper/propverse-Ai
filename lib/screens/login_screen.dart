import 'package:flutter/material.dart';

import '../core/api.dart';
import '../theme.dart';
import '../ui/ui_kit.dart';
import 'home_screen.dart';
import 'register_screen.dart';

class LoginScreen extends StatefulWidget {
  const LoginScreen({super.key});
  @override
  State<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends State<LoginScreen> {
  final email = TextEditingController();
  final pass = TextEditingController();
  bool busy = false;
  bool hide = true;
  String? error;

  @override
  void dispose() {
    email.dispose();
    pass.dispose();
    super.dispose();
  }

  Future<void> _login() async {
    if (email.text.trim().isEmpty || pass.text.isEmpty) {
      setState(() => error = 'Please enter your email and password');
      return;
    }
    FocusScope.of(context).unfocus();
    setState(() {
      busy = true;
      error = null;
    });
    try {
      await Api.login(email.text.trim(), pass.text);
      if (!mounted) return;
      Navigator.pushAndRemoveUntil(
          context, MaterialPageRoute(builder: (_) => const HomeScreen()), (_) => false);
      return;
    } catch (e) {
      if (mounted) setState(() => error = e.toString());
    }
    if (mounted) setState(() => busy = false);
  }

  @override
  Widget build(BuildContext context) {
    final top = MediaQuery.of(context).padding.top;
    return Scaffold(
      backgroundColor: AppColors.white,
      body: SingleChildScrollView(
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          // ---------- brand header ----------
          Container(
            padding: EdgeInsets.fromLTRB(24, top + 40, 24, 46),
            decoration: const BoxDecoration(
              color: AppColors.black,
              borderRadius: BorderRadius.vertical(bottom: Radius.circular(36)),
            ),
            child: const Column(children: [
              AppLogo(size: 112, onDark: true),
              SizedBox(height: 18),
              Text('Propverse',
                  style: TextStyle(
                      color: AppColors.white,
                      fontSize: 30,
                      fontWeight: FontWeight.w800,
                      letterSpacing: -.6)),
              SizedBox(height: 8),
              Text('Plumber  •  Electrician  •  Painter  •  Carpenter & more',
                  textAlign: TextAlign.center,
                  style: TextStyle(color: AppColors.onDarkMuted, fontSize: 12.5)),
            ]),
          ),
          // ---------- form ----------
          Center(
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 460),
              child: Padding(
                padding: const EdgeInsets.fromLTRB(24, 30, 24, 28),
                child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                  const Text('Welcome back',
                      style: TextStyle(fontSize: 26, fontWeight: FontWeight.w800, letterSpacing: -.6)),
                  const SizedBox(height: 4),
                  const Text('Login to book and track your services',
                      style: TextStyle(color: AppColors.grey)),
                  const SizedBox(height: 24),
                  TextField(
                    controller: email,
                    keyboardType: TextInputType.emailAddress,
                    textInputAction: TextInputAction.next,
                    decoration: const InputDecoration(
                        hintText: 'Email', prefixIcon: Icon(Icons.mail_outline_rounded)),
                  ),
                  const SizedBox(height: 14),
                  TextField(
                    controller: pass,
                    obscureText: hide,
                    onSubmitted: (_) => _login(),
                    decoration: InputDecoration(
                      hintText: 'Password',
                      prefixIcon: const Icon(Icons.lock_outline_rounded),
                      suffixIcon: IconButton(
                        icon: Icon(hide ? Icons.visibility_off_outlined : Icons.visibility_outlined),
                        onPressed: () => setState(() => hide = !hide),
                      ),
                    ),
                  ),
                  if (error != null) ...[
                    const SizedBox(height: 16),
                    ErrorBanner(error!),
                  ],
                  const SizedBox(height: 24),
                  PrimaryButton(label: 'Login', loading: busy, onPressed: _login),
                  const SizedBox(height: 24),
                  const Row(children: [
                    Expanded(child: Divider()),
                    Padding(
                      padding: EdgeInsets.symmetric(horizontal: 12),
                      child: Text('New to Propverse?',
                          style: TextStyle(fontSize: 12.5, color: AppColors.grey)),
                    ),
                    Expanded(child: Divider()),
                  ]),
                  const SizedBox(height: 18),
                  OutlinedButton(
                    onPressed: () => Navigator.push(
                        context, MaterialPageRoute(builder: (_) => const RegisterScreen())),
                    child: const Text('Create an account'),
                  ),
                ]),
              ),
            ),
          ),
        ]),
      ),
    );
  }
}
