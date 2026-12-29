import 'package:flutter/material.dart';
import '../api.dart';
import '../service_types.dart';
import '../theme.dart';
import '../widgets.dart';
import 'login_screen.dart';

/// Service professional profile.
class ProfileScreen extends StatefulWidget {
  const ProfileScreen({super.key});

  @override
  State<ProfileScreen> createState() => _ProfileScreenState();
}

class _ProfileScreenState extends State<ProfileScreen> {
  Map<String, dynamic>? stats;

  @override
  void initState() {
    super.initState();
    loadStats();
  }

  Future<void> loadStats() async {
    try {
      final s = await Api.providerStats();
      if (mounted) setState(() => stats = s);
    } catch (_) {}
  }

  Future<void> editProfile() async {
    final name = TextEditingController(text: '${Api.user?['name'] ?? ''}');
    final phone = TextEditingController(text: '${Api.user?['phone'] ?? ''}');
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Edit profile'),
        content: Column(mainAxisSize: MainAxisSize.min, children: [
          TextField(
              controller: name,
              decoration: const InputDecoration(hintText: 'Full name')),
          const SizedBox(height: 12),
          TextField(
              controller: phone,
              keyboardType: TextInputType.phone,
              decoration: const InputDecoration(hintText: 'Phone')),
        ]),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('Cancel')),
          TextButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('Save')),
        ],
      ),
    );
    if (ok != true) return;
    try {
      await Api.updateProfile(name.text.trim(), phone.text.trim());
      if (!mounted) return;
      setState(() {});
      snack(context, 'Profile updated');
    } catch (e) {
      if (mounted) snack(context, errText(e));
    }
  }

  Future<void> changePassword() async {
    final oldPw = TextEditingController();
    final newPw = TextEditingController();
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Change password'),
        content: Column(mainAxisSize: MainAxisSize.min, children: [
          TextField(
              controller: oldPw,
              obscureText: true,
              decoration: const InputDecoration(hintText: 'Old password')),
          const SizedBox(height: 12),
          TextField(
              controller: newPw,
              obscureText: true,
              decoration:
                  const InputDecoration(hintText: 'New password (min 6)')),
        ]),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('Cancel')),
          TextButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('Update')),
        ],
      ),
    );
    if (ok != true) return;
    if (newPw.text.length < 6) {
      if (mounted) snack(context, 'New password minimum 6 characters');
      return;
    }
    try {
      await Api.changePassword(oldPw.text, newPw.text);
      if (mounted) snack(context, 'Password changed');
    } catch (e) {
      if (mounted) snack(context, errText(e));
    }
  }

  Future<void> signOut() async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Logout?'),
        content: const Text('Do you want to log out?'),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('No')),
          TextButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('Logout')),
        ],
      ),
    );
    if (ok != true) return;
    await Api.logout();
    if (!mounted) return;
    Navigator.pushAndRemoveUntil(context,
        MaterialPageRoute(builder: (_) => const LoginScreen()), (_) => false);
  }

  Widget stat(String value, String label) => Expanded(
        child: Column(children: [
          Text(value,
              style: const TextStyle(
                  fontSize: 22,
                  fontWeight: FontWeight.w800,
                  color: AppColors.white)),
          const SizedBox(height: 2),
          Text(label,
              style: const TextStyle(fontSize: 12, color: AppColors.grey)),
        ]),
      );

  Widget actionTile(IconData icon, String title, VoidCallback onTap) =>
      ListTile(
        onTap: onTap,
        leading: Container(
          width: 38,
          height: 38,
          decoration: const BoxDecoration(
              color: AppColors.bg, shape: BoxShape.circle),
          child: Icon(icon, size: 20),
        ),
        title: Text(title, style: const TextStyle(fontWeight: FontWeight.w600)),
        trailing: const Icon(Icons.chevron_right, color: AppColors.grey),
      );

  @override
  Widget build(BuildContext context) {
    final u = Api.user ?? {};
    final name = (u['name'] ?? '').toString();
    final avg = stats?['avg_rating'];

    return RefreshIndicator(
      color: AppColors.black,
      onRefresh: loadStats,
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: EdgeInsets.zero,
        children: [
          // ---------- black header ----------
          Container(
            padding: const EdgeInsets.fromLTRB(24, 8, 24, 28),
            decoration: const BoxDecoration(
              color: AppColors.black,
              borderRadius: BorderRadius.vertical(bottom: Radius.circular(30)),
            ),
            child: Column(children: [
              InitialAvatar(name, radius: 40, dark: false),
              const SizedBox(height: 14),
              Text(name,
                  style: const TextStyle(
                      color: AppColors.white,
                      fontSize: 21,
                      fontWeight: FontWeight.w800)),
              const SizedBox(height: 4),
              Text('${u['email'] ?? ''}',
                  style: const TextStyle(color: AppColors.grey, fontSize: 13)),
              const SizedBox(height: 12),
              Pill(servicesLabel(u['service_type'])),
              const SizedBox(height: 20),
              Container(
                padding: const EdgeInsets.symmetric(vertical: 16),
                decoration: BoxDecoration(
                    color: AppColors.darkGrey,
                    borderRadius: BorderRadius.circular(16)),
                child: Row(children: [
                  stat('${stats?['completed'] ?? '-'}', 'Completed'),
                  stat('${stats?['active'] ?? '-'}', 'Active'),
                  stat(avg == null ? '-' : (avg as num).toStringAsFixed(1),
                      'Rating'),
                ]),
              ),
            ]),
          ),

          // ---------- body ----------
          Padding(
            padding: const EdgeInsets.all(20),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const SectionTitle('Contact'),
                Card(
                  child: Column(children: [
                    ListTile(
                        leading: const Icon(Icons.mail_outline),
                        title: Text('${u['email'] ?? ''}')),
                    const Divider(height: 1),
                    ListTile(
                        leading: const Icon(Icons.phone_outlined),
                        title: Text('${u['phone'] ?? '-'}')),
                  ]),
                ),
                const SizedBox(height: 22),
                const SectionTitle('Account'),
                Card(
                  child: Column(children: [
                    actionTile(Icons.edit_outlined, 'Edit profile', editProfile),
                    const Divider(height: 1),
                    actionTile(Icons.lock_outline, 'Change password',
                        changePassword),
                  ]),
                ),
                const SizedBox(height: 22),
                SizedBox(
                  width: double.infinity,
                  child: ElevatedButton.icon(
                      icon: const Icon(Icons.logout),
                      label: const Text('Logout'),
                      onPressed: signOut),
                ),
                const SizedBox(height: 28),
                const Center(child: AppLogo(size: 44)),
                const SizedBox(height: 6),
                const Center(
                  child: Text('Propverse Services  •  v1.0.0',
                      style: TextStyle(fontSize: 12, color: AppColors.grey)),
                ),
                const SizedBox(height: 8),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
