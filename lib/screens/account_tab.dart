import 'package:flutter/material.dart';

import '../core/api.dart';
import '../core/models.dart';
import '../theme.dart';
import '../ui/ui_kit.dart';
import 'doc_picker.dart';
import 'login_screen.dart';
import 'signup_flow.dart';

class AccountTab extends StatefulWidget {
  const AccountTab({super.key});
  @override
  State<AccountTab> createState() => _AccountTabState();
}

class _AccountTabState extends State<AccountTab> {
  Earnings? e;
  String? uploading;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      await Api.loadProfile();
      final r = await Api.earnings();
      if (mounted) setState(() => e = r);
    } catch (_) {
      if (mounted) setState(() {});
    }
  }

  Future<void> _upload(String kind) async {
    setState(() => uploading = kind);
    final err = await pickAndUploadDocument(kind);
    if (!mounted) return;
    setState(() => uploading = null);
    if (err == null) {
      showSnack(context, 'Document uploaded');
    } else if (err != 'cancelled') {
      showSnack(context, err);
    }
  }


  Future<void> _logout() async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('Logout?'),
        content: const Text('You will go offline and stop receiving jobs.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Stay')),
          TextButton(onPressed: () => Navigator.pop(c, true), child: const Text('Logout')),
        ],
      ),
    );
    if (ok != true) return;
    try {
      if (Api.profile?.available == true) await Api.setAvailable(false);
    } catch (_) {}
    await Api.logout();
    if (!mounted) return;
    Navigator.pushAndRemoveUntil(context, MaterialPageRoute(builder: (_) => const LoginScreen()), (_) => false);
  }

  Widget _row(IconData icon, String label, String? value) {
    if (value == null || value.isEmpty) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 8),
      child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Icon(icon, size: 19, color: AppColors.grey),
        const SizedBox(width: 12),
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(label, style: const TextStyle(color: AppColors.grey, fontSize: 12)),
            const SizedBox(height: 2),
            Text(value, style: const TextStyle(fontWeight: FontWeight.w600, height: 1.3)),
          ]),
        ),
      ]),
    );
  }

  @override
  Widget build(BuildContext context) {
    final p = Api.profile;
    final skills = [for (final k in p?.skills ?? <String>[]) serviceByKey(k)];
    return Scaffold(
      appBar: AppBar(title: const Text('Account')),
      body: RefreshIndicator(
        onRefresh: _load,
        child: ListView(
          physics: const AlwaysScrollableScrollPhysics(),
          padding: const EdgeInsets.fromLTRB(20, 4, 20, 28),
          children: [
            Container(
              padding: const EdgeInsets.all(22),
              decoration: BoxDecoration(color: AppColors.black, borderRadius: BorderRadius.circular(26)),
              child: Row(children: [
                CircleAvatar(
                  radius: 32,
                  backgroundColor: AppColors.white,
                  child: Text(Api.name.isEmpty ? '?' : Api.name[0].toUpperCase(),
                      style: const TextStyle(color: AppColors.black, fontSize: 26, fontWeight: FontWeight.w800)),
                ),
                const SizedBox(width: 16),
                Expanded(
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Text(Api.name,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(color: AppColors.white, fontSize: 21, fontWeight: FontWeight.w800, letterSpacing: -.4)),
                    const SizedBox(height: 4),
                    Text(p?.email ?? '${Api.user['email'] ?? ''}',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(color: AppColors.onDarkMuted, fontSize: 13)),
                    const SizedBox(height: 10),
                    Row(children: [
                      Container(
                        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                        decoration: BoxDecoration(color: AppColors.darkGrey, borderRadius: BorderRadius.circular(20)),
                        child: Text(p?.approved == true ? 'VERIFIED PRO' : 'UNDER REVIEW',
                            style: const TextStyle(color: AppColors.white, fontSize: 10.5, fontWeight: FontWeight.w800, letterSpacing: 1)),
                      ),
                      if (e?.avgRating != null) ...[
                        const SizedBox(width: 8),
                        Text('${e!.avgRating} ★', style: const TextStyle(color: AppColors.white, fontWeight: FontWeight.w800)),
                      ],
                    ]),
                  ]),
                ),
              ]),
            ),
            const SizedBox(height: 26),
            const SectionHeader('My services'),
            if (skills.isEmpty)
              const Text('No services added yet', style: TextStyle(color: AppColors.grey))
            else
              for (final s in skills)
                Padding(
                  padding: const EdgeInsets.only(bottom: 10),
                  child: AppCard(
                    child: Row(children: [
                      IconBadge(s.icon, dark: true),
                      const SizedBox(width: 14),
                      Expanded(
                        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                          Text(s.worker, style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 15.5)),
                          const SizedBox(height: 3),
                          Text(
                              (() {
                                final sp = p?.listFor(s.key, 'specialities') ?? [];
                                return sp.isEmpty ? s.label : sp.take(3).join(', ') + (sp.length > 3 ? ' +${sp.length - 3} more' : '');
                              })(),
                              maxLines: 2,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(color: AppColors.grey, fontSize: 12.5, height: 1.3)),
                        ]),
                      ),
                    ]),
                  ),
                ),
            const SizedBox(height: 16),
            const SectionHeader('Documents'),
            for (final d in documentKinds)
              Padding(
                padding: const EdgeInsets.only(bottom: 10),
                child: AppCard(
                  child: Row(children: [
                    IconBadge((p?.documents.contains(d[0]) ?? false) ? Icons.check_rounded : Icons.upload_file_rounded,
                        dark: p?.documents.contains(d[0]) ?? false),
                    const SizedBox(width: 14),
                    Expanded(
                      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                        Text(d[1], style: const TextStyle(fontWeight: FontWeight.w800)),
                        const SizedBox(height: 2),
                        Text((p?.documents.contains(d[0]) ?? false) ? 'Uploaded' : 'Not uploaded',
                            style: const TextStyle(color: AppColors.grey, fontSize: 12.5)),
                      ]),
                    ),
                    uploading == d[0]
                        ? const SizedBox(width: 22, height: 22, child: CircularProgressIndicator(strokeWidth: 2.2))
                        : OutlinedButton(
                            style: OutlinedButton.styleFrom(minimumSize: const Size(0, 40), padding: const EdgeInsets.symmetric(horizontal: 16)),
                            onPressed: uploading != null ? null : () => _upload(d[0]),
                            child: Text((p?.documents.contains(d[0]) ?? false) ? 'Replace' : 'Upload'),
                          ),
                  ]),
                ),
              ),
            const SizedBox(height: 16),
            const SectionHeader('Details'),
            AppCard(
              child: Column(children: [
                _row(Icons.workspace_premium_outlined, 'Experience',
                    p == null ? null : (p.experienceYears == 0 ? 'Fresher' : '${p.experienceYears} years')),
                _row(Icons.location_on_outlined, 'Service area', p?.serviceArea),
                _row(Icons.notes_rounded, 'About', p?.bio),
              ]),
            ),
            const SizedBox(height: 14),
            OutlinedButton.icon(
              icon: const Icon(Icons.edit_outlined),
              label: const Text('Edit services & details'),
              onPressed: () async {
                final changed = await Navigator.push<bool>(
                    context, MaterialPageRoute(builder: (_) => const SignupFlow(editMode: true)));
                if (changed == true) _load();
              },
            ),
            const SizedBox(height: 10),
            OutlinedButton.icon(icon: const Icon(Icons.logout_rounded), label: const Text('Logout'), onPressed: _logout),
          ],
        ),
      ),
    );
  }
}
