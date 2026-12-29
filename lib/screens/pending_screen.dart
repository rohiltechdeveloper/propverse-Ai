import 'package:flutter/material.dart';

import '../core/api.dart';
import '../theme.dart';
import '../ui/ui_kit.dart';
import 'gate.dart';
import 'login_screen.dart';

/// Shown while an application is waiting for approval (or was rejected).
class PendingScreen extends StatefulWidget {
  const PendingScreen({super.key});
  @override
  State<PendingScreen> createState() => _PendingScreenState();
}

class _PendingScreenState extends State<PendingScreen> {
  bool busy = false;

  Future<void> _check() async {
    setState(() => busy = true);
    try {
      await Api.loadProfile();
      if (!mounted) return;
      if (Api.profile?.approved == true) {
        goToEntry(context);
        return;
      }
      showSnack(context, 'Still ${Api.profile?.verificationStatus == 'rejected' ? 'rejected' : 'under review'}');
    } catch (e) {
      if (mounted) showSnack(context, e.toString());
    }
    if (mounted) setState(() => busy = false);
  }

  @override
  Widget build(BuildContext context) {
    final rejected = Api.profile?.verificationStatus == 'rejected';
    return Scaffold(
      body: SafeArea(
        child: Center(
          child: Padding(
            padding: const EdgeInsets.all(28),
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              Container(
                width: 96,
                height: 96,
                decoration: const BoxDecoration(color: AppColors.black, shape: BoxShape.circle),
                child: Icon(rejected ? Icons.block_rounded : Icons.hourglass_top_rounded,
                    color: AppColors.white, size: 44),
              ),
              const SizedBox(height: 26),
              Text(rejected ? 'Application not approved' : 'Application under review',
                  textAlign: TextAlign.center,
                  style: const TextStyle(fontSize: 24, fontWeight: FontWeight.w800, letterSpacing: -.5)),
              const SizedBox(height: 10),
              Text(
                  rejected
                      ? 'Your application could not be approved. Please contact Propverse support.'
                      : 'Thanks, ${Api.firstName}! We are checking your details. You can start earning as soon as you are approved.',
                  textAlign: TextAlign.center,
                  style: const TextStyle(color: AppColors.grey, height: 1.5)),
              const SizedBox(height: 28),
              SizedBox(
                  width: 260,
                  child: PrimaryButton(label: 'Check status', loading: busy, onPressed: _check)),
              const SizedBox(height: 10),
              TextButton(
                onPressed: () async {
                  await Api.logout();
                  if (!context.mounted) return;
                  Navigator.pushAndRemoveUntil(
                      context, MaterialPageRoute(builder: (_) => const LoginScreen()), (_) => false);
                },
                child: const Text('Logout'),
              ),
            ]),
          ),
        ),
      ),
    );
  }
}
