import 'package:flutter/material.dart';

import '../core/api.dart';
import '../core/models.dart';
import '../theme.dart';
import '../ui/ui_kit.dart';
import 'doc_picker.dart';
import 'gate.dart';
import 'login_screen.dart';

enum _Step { account, trades, details, work, docs, payout, review }

/// Registration wizard (like a driver application):
/// account -> services -> trade details -> experience & area -> documents -> payout -> submit.
/// editMode = true: same screens, used from Account to change services / details.
class SignupFlow extends StatefulWidget {
  final bool editMode;
  const SignupFlow({super.key, this.editMode = false});

  @override
  State<SignupFlow> createState() => _SignupFlowState();
}

class _SignupFlowState extends State<SignupFlow> {
  late final List<_Step> steps;
  int i = 0;

  final name = TextEditingController();
  final phone = TextEditingController();
  final email = TextEditingController();
  final pass = TextEditingController();
  bool hide = true;

  final Set<String> skills = {};
  final Map<String, Set<String>> specs = {};
  final Map<String, Set<String>> tools = {};
  final Map<String, TextEditingController> licence = {};
  int years = 0;
  final area = TextEditingController();
  final fee = TextEditingController();
  final bio = TextEditingController();
  final upi = TextEditingController();
  Set<String> docs = {};
  String? uploading;
  bool confirm = false;
  bool busy = false;
  String? error;

  _Step get step => steps[i];
  Set<String> _specs(String k) => specs.putIfAbsent(k, () => <String>{});
  Set<String> _tools(String k) => tools.putIfAbsent(k, () => <String>{});
  TextEditingController _lic(String k) => licence.putIfAbsent(k, () => TextEditingController());
  List<ServiceInfo> get chosen => [for (final s in serviceCatalog) if (skills.contains(s.key)) s];

  @override
  void initState() {
    super.initState();
    final needsAccount = !widget.editMode && Api.token == null;
    steps = [
      if (needsAccount) _Step.account,
      _Step.trades,
      _Step.details,
      _Step.work,
      _Step.docs,
      _Step.payout,
      _Step.review,
    ];
    _prefill();
  }

  void _prefill() {
    final p = Api.profile;
    if (p == null) return;
    skills.addAll(p.skills);
    for (final s in p.skills) {
      _specs(s).addAll(p.listFor(s, 'specialities'));
      _tools(s).addAll(p.listFor(s, 'tools'));
      _lic(s).text = p.licenceFor(s);
    }
    if (p.complete) {
      years = p.experienceYears;
      area.text = p.serviceArea;
      fee.text = p.visitFee == null ? '' : p.visitFee!.toStringAsFixed(0);
      bio.text = p.bio ?? '';
      upi.text = p.upiId ?? '';
    }
    docs = p.documents.toSet();
  }

  @override
  void dispose() {
    for (final c in [name, phone, email, pass, area, fee, bio, upi, ...licence.values]) {
      c.dispose();
    }
    super.dispose();
  }

  // ------------------------------------------------------------ navigation
  void _back() {
    if (i > 0) {
      setState(() {
        i--;
        error = null;
      });
    } else if (Navigator.canPop(context)) {
      Navigator.pop(context);
    }
  }

  Future<void> _next() async {
    final err = await _validate();
    if (err == 'done' || !mounted) return; // already moved to the next screen
    if (err != null) {
      setState(() => error = err);
      return;
    }
    setState(() => error = null);
    if (i < steps.length - 1) {
      setState(() => i++);
    } else {
      await _submit();
    }
  }

  Future<String?> _validate() async {
    switch (step) {
      case _Step.account:
        if (Api.token != null) return null; // account already created
        if (name.text.trim().length < 2 ||
            phone.text.trim().length < 8 ||
            !email.text.contains('@') ||
            pass.text.length < 6) {
          return 'Please fill all fields (password: minimum 6 characters)';
        }
        setState(() => busy = true);
        try {
          await Api.register(
              name: name.text.trim(), phone: phone.text.trim(), email: email.text.trim(), password: pass.text);
          await Api.login(email.text.trim(), pass.text);
          if (mounted && Api.profile?.complete == true) {
            goToEntry(context);
            return 'done';
          }
          docs = Api.profile?.documents.toSet() ?? {};
        } catch (e) {
          return e.toString();
        } finally {
          if (mounted) setState(() => busy = false);
        }
        return null;
      case _Step.trades:
        return skills.isEmpty ? 'Select at least one service you provide' : null;
      case _Step.details:
        for (final s in chosen) {
          if (_specs(s.key).isEmpty) return 'Select at least one thing you do under ${s.worker}';
        }
        return null;
      case _Step.work:
        return area.text.trim().length < 2 ? 'Enter the area where you work' : null;
      case _Step.docs:
        if (Api.profile?.requireDocuments == true && !(docs.contains('photo') && docs.contains('id_proof'))) {
          return 'Upload your photo and ID proof to continue';
        }
        return null;
      case _Step.payout:
        final u = upi.text.trim();
        return (u.isNotEmpty && !u.contains('@')) ? 'UPI id looks like name@bank' : null;
      case _Step.review:
        return confirm ? null : 'Please confirm that your details are correct';
    }
  }

  Future<void> _submit() async {
    setState(() => busy = true);
    try {
      final details = <String, dynamic>{
        for (final s in chosen)
          s.key: {
            'specialities': _specs(s.key).toList(),
            'tools': _tools(s.key).toList(),
            'licence': _lic(s.key).text.trim().isEmpty ? null : _lic(s.key).text.trim(),
          }
      };
      await Api.saveProfile(
        skills: [for (final s in chosen) s.key],
        skillDetails: details,
        experienceYears: years,
        serviceArea: area.text.trim(),
        bio: bio.text.trim().isEmpty ? null : bio.text.trim(),
        visitFee: double.tryParse(fee.text.trim()),
        upiId: upi.text.trim().isEmpty ? null : upi.text.trim(),
        available: Api.profile?.available ?? false,
      );
      if (!mounted) return;
      if (widget.editMode) {
        showSnack(context, 'Details updated');
        Navigator.pop(context, true);
      } else {
        goToEntry(context);
      }
      return;
    } catch (e) {
      if (mounted) setState(() => error = e.toString());
    }
    if (mounted) setState(() => busy = false);
  }

  Future<void> _upload(String kind) async {
    setState(() {
      uploading = kind;
      error = null;
    });
    final err = await pickAndUploadDocument(kind);
    if (!mounted) return;
    setState(() {
      uploading = null;
      if (err == null) {
        docs = Api.profile?.documents.toSet() ?? {...docs, kind};
      } else if (err != 'cancelled') {
        error = err;
      }
    });
  }

  // ----------------------------------------------------------------- pieces
  Widget _title(String t, String s) => Padding(
        padding: const EdgeInsets.only(bottom: 22),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(t, style: const TextStyle(fontSize: 26, fontWeight: FontWeight.w800, letterSpacing: -.6)),
          const SizedBox(height: 6),
          Text(s, style: const TextStyle(color: AppColors.grey, height: 1.45)),
        ]),
      );

  Widget _label(String t, [String? sub]) => Padding(
        padding: const EdgeInsets.only(bottom: 8, top: 18),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(t, style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 14)),
          if (sub != null) Text(sub, style: const TextStyle(color: AppColors.grey, fontSize: 12)),
        ]),
      );

  Widget _chip(String text, bool on, VoidCallback tap) => GestureDetector(
        onTap: tap,
        child: AnimatedContainer(
          duration: const Duration(milliseconds: 150),
          padding: const EdgeInsets.symmetric(horizontal: 13, vertical: 9),
          decoration: BoxDecoration(
            color: on ? AppColors.black : AppColors.lightGrey,
            borderRadius: BorderRadius.circular(12),
          ),
          child: Row(mainAxisSize: MainAxisSize.min, children: [
            if (on) ...[const Icon(Icons.check_rounded, size: 15, color: AppColors.white), const SizedBox(width: 5)],
            Text(text,
                style: TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w600,
                    color: on ? AppColors.white : AppColors.black)),
          ]),
        ),
      );

  Widget _accountStep() {
    if (Api.token != null) {
      return Column(children: [
        _title('Account created', 'Your login is ready. Continue to add your services.'),
        AppCard(
          child: Row(children: [
            const IconBadge(Icons.check_rounded, dark: true),
            const SizedBox(width: 14),
            Expanded(
                child: Text(Api.name, style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 16))),
          ]),
        ),
      ]);
    }
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      _title('Create your account', 'Join Propverse Services and start getting house service jobs near you.'),
      TextField(
          controller: name,
          textCapitalization: TextCapitalization.words,
          decoration: const InputDecoration(hintText: 'Full name', prefixIcon: Icon(Icons.person_outline_rounded))),
      const SizedBox(height: 12),
      TextField(
          controller: phone,
          keyboardType: TextInputType.phone,
          decoration: const InputDecoration(hintText: 'Mobile number', prefixIcon: Icon(Icons.phone_outlined))),
      const SizedBox(height: 12),
      TextField(
          controller: email,
          keyboardType: TextInputType.emailAddress,
          decoration: const InputDecoration(hintText: 'Email', prefixIcon: Icon(Icons.mail_outline_rounded))),
      const SizedBox(height: 12),
      TextField(
        controller: pass,
        obscureText: hide,
        decoration: InputDecoration(
          hintText: 'Password (minimum 6 characters)',
          prefixIcon: const Icon(Icons.lock_outline_rounded),
          suffixIcon: IconButton(
            icon: Icon(hide ? Icons.visibility_off_outlined : Icons.visibility_outlined),
            onPressed: () => setState(() => hide = !hide),
          ),
        ),
      ),
    ]);
  }

  Widget _tradesStep() {
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      _title('What work do you do?', 'Choose every service you can provide. You will get job requests for all of them.'),
      GridView.count(
        crossAxisCount: 2,
        shrinkWrap: true,
        physics: const NeverScrollableScrollPhysics(),
        mainAxisSpacing: 10,
        crossAxisSpacing: 10,
        childAspectRatio: 1.9,
        children: [
          for (final s in serviceCatalog)
            GestureDetector(
              onTap: () => setState(() {
                if (!skills.add(s.key)) skills.remove(s.key);
              }),
              child: AnimatedContainer(
                duration: const Duration(milliseconds: 160),
                padding: const EdgeInsets.all(12),
                decoration: BoxDecoration(
                  color: skills.contains(s.key) ? AppColors.black : AppColors.white,
                  borderRadius: BorderRadius.circular(16),
                  border: Border.all(color: skills.contains(s.key) ? AppColors.black : AppColors.border),
                ),
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisAlignment: MainAxisAlignment.spaceBetween, children: [
                  Row(mainAxisAlignment: MainAxisAlignment.spaceBetween, children: [
                    Icon(s.icon, size: 22, color: skills.contains(s.key) ? AppColors.white : AppColors.black),
                    if (skills.contains(s.key))
                      const Icon(Icons.check_circle_rounded, size: 18, color: AppColors.white),
                  ]),
                  Text(s.worker,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                          fontWeight: FontWeight.w800,
                          fontSize: 13.5,
                          height: 1.15,
                          color: skills.contains(s.key) ? AppColors.white : AppColors.black)),
                ]),
              ),
            ),
        ],
      ),
    ]);
  }

  Widget _detailsStep() {
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      _title('Tell us about your skills', 'We match jobs with what you actually fix, so choose honestly.'),
      for (final s in chosen)
        Padding(
          padding: const EdgeInsets.only(bottom: 16),
          child: AppCard(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Row(children: [
                IconBadge(s.icon, dark: true, size: 40),
                const SizedBox(width: 12),
                Expanded(
                    child: Text(s.worker, style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 17))),
              ]),
              _label('What do you do?', 'Select all that apply'),
              Wrap(spacing: 8, runSpacing: 8, children: [
                for (final it in s.issues)
                  _chip(it, _specs(s.key).contains(it), () => setState(() {
                        if (!_specs(s.key).add(it)) _specs(s.key).remove(it);
                      })),
              ]),
              _label('Tools & equipment you have', 'Optional'),
              Wrap(spacing: 8, runSpacing: 8, children: [
                for (final it in s.tools)
                  _chip(it, _tools(s.key).contains(it), () => setState(() {
                        if (!_tools(s.key).add(it)) _tools(s.key).remove(it);
                      })),
              ]),
              if (s.licenceLabel != null) ...[
                _label(s.licenceLabel!),
                TextField(controller: _lic(s.key), decoration: const InputDecoration(hintText: 'Licence number')),
              ],
            ]),
          ),
        ),
    ]);
  }

  Widget _workStep() {
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      _title('Experience & area', 'Customers see this when they get matched with you.'),
      _label('Years of experience'),
      Container(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
        decoration: BoxDecoration(color: AppColors.lightGrey, borderRadius: BorderRadius.circular(14)),
        child: Row(children: [
          IconButton(
              onPressed: years > 0 ? () => setState(() => years--) : null,
              icon: const Icon(Icons.remove_circle_outline_rounded)),
          Expanded(
            child: Text(years == 0 ? 'Fresher' : '$years ${years == 1 ? 'year' : 'years'}',
                textAlign: TextAlign.center, style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 16)),
          ),
          IconButton(
              onPressed: years < 50 ? () => setState(() => years++) : null,
              icon: const Icon(Icons.add_circle_outline_rounded)),
        ]),
      ),
      _label('Service area', 'City or areas where you take up jobs'),
      TextField(
          controller: area,
          decoration: const InputDecoration(
              hintText: 'e.g. Chennai - Anna Nagar, Adyar', prefixIcon: Icon(Icons.location_on_outlined))),
      _label('Visit charge (optional)', 'Your minimum charge per visit'),
      TextField(
          controller: fee,
          keyboardType: TextInputType.number,
          decoration: const InputDecoration(hintText: 'e.g. 250', prefixText: '₹ ')),
      _label('About you (optional)'),
      TextField(
          controller: bio,
          maxLines: 3,
          textCapitalization: TextCapitalization.sentences,
          decoration: const InputDecoration(hintText: 'Past work, languages you speak...')),
    ]);
  }

  Widget _docsStep() {
    final require = Api.profile?.requireDocuments == true;
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      _title('Verify your identity',
          require ? 'Your photo and ID proof are required.' : 'Add your documents to get approved faster and win customer trust.'),
      for (final d in documentKinds)
        Padding(
          padding: const EdgeInsets.only(bottom: 12),
          child: AppCard(
            child: Row(children: [
              IconBadge(docs.contains(d[0]) ? Icons.check_rounded : Icons.upload_file_rounded,
                  dark: docs.contains(d[0])),
              const SizedBox(width: 14),
              Expanded(
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text(d[1], style: const TextStyle(fontWeight: FontWeight.w800)),
                  const SizedBox(height: 2),
                  Text(docs.contains(d[0]) ? 'Uploaded' : d[2],
                      style: const TextStyle(color: AppColors.grey, fontSize: 12.5)),
                ]),
              ),
              uploading == d[0]
                  ? const SizedBox(width: 22, height: 22, child: CircularProgressIndicator(strokeWidth: 2.2))
                  : OutlinedButton(
                      style: OutlinedButton.styleFrom(minimumSize: const Size(0, 40), padding: const EdgeInsets.symmetric(horizontal: 16)),
                      onPressed: uploading != null ? null : () => _upload(d[0]),
                      child: Text(docs.contains(d[0]) ? 'Replace' : 'Upload'),
                    ),
            ]),
          ),
        ),
    ]);
  }

  Widget _payoutStep() {
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      _title('Get paid', 'Add your UPI id for payouts. You can change it any time from Account.'),
      _label('UPI id (optional)'),
      TextField(
          controller: upi,
          keyboardType: TextInputType.emailAddress,
          decoration: const InputDecoration(hintText: 'name@bank', prefixIcon: Icon(Icons.account_balance_wallet_outlined))),
    ]);
  }

  Widget _reviewStep() {
    Widget row(String k, String v) => Padding(
          padding: const EdgeInsets.symmetric(vertical: 7),
          child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            SizedBox(width: 110, child: Text(k, style: const TextStyle(color: AppColors.grey))),
            Expanded(child: Text(v, style: const TextStyle(fontWeight: FontWeight.w600, height: 1.3))),
          ]),
        );
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      _title('Review & submit', widget.editMode ? 'Check your details and save.' : 'One last look before you send your application.'),
      AppCard(
        child: Column(children: [
          row('Services', chosen.map((s) => s.worker).join(', ')),
          row('Experience', years == 0 ? 'Fresher' : '$years years'),
          row('Area', area.text.trim()),
          row('Visit charge', fee.text.trim().isEmpty ? '-' : '₹${fee.text.trim()}'),
          row('Documents', docs.isEmpty ? 'None uploaded' : '${docs.length} uploaded'),
          row('UPI id', upi.text.trim().isEmpty ? '-' : upi.text.trim()),
        ]),
      ),
      const SizedBox(height: 14),
      GestureDetector(
        onTap: () => setState(() => confirm = !confirm),
        child: Row(children: [
          Icon(confirm ? Icons.check_box_rounded : Icons.check_box_outline_blank_rounded, size: 26),
          const SizedBox(width: 10),
          const Expanded(
              child: Text('I confirm that the details above are true.', style: TextStyle(fontWeight: FontWeight.w600))),
        ]),
      ),
    ]);
  }

  @override
  Widget build(BuildContext context) {
    final last = i == steps.length - 1;
    final body = switch (step) {
      _Step.account => _accountStep(),
      _Step.trades => _tradesStep(),
      _Step.details => _detailsStep(),
      _Step.work => _workStep(),
      _Step.docs => _docsStep(),
      _Step.payout => _payoutStep(),
      _Step.review => _reviewStep(),
    };
    return Scaffold(
      appBar: AppBar(
        automaticallyImplyLeading: false,
        leading: (i > 0 || Navigator.canPop(context))
            ? IconButton(icon: const Icon(Icons.arrow_back_rounded), onPressed: _back)
            : null,
        title: Text(widget.editMode ? 'Edit details' : 'Become a Pro', style: const TextStyle(fontSize: 17)),
        actions: [
          if (!widget.editMode && Api.token != null)
            TextButton(
              onPressed: () async {
                await Api.logout();
                if (!context.mounted) return;
                Navigator.pushAndRemoveUntil(
                    context, MaterialPageRoute(builder: (_) => const LoginScreen()), (_) => false);
              },
              child: const Text('Logout'),
            ),
        ],
      ),
      body: Column(children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(20, 0, 20, 8),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            LinearProgressIndicator(
              value: (i + 1) / steps.length,
              minHeight: 5,
              borderRadius: BorderRadius.circular(5),
              backgroundColor: AppColors.lightGrey,
              color: AppColors.black,
            ),
            const SizedBox(height: 8),
            Text('Step ${i + 1} of ${steps.length}', style: const TextStyle(color: AppColors.grey, fontSize: 12)),
          ]),
        ),
        Expanded(
          child: SingleChildScrollView(
            padding: const EdgeInsets.fromLTRB(20, 12, 20, 24),
            child: Center(
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 560),
                child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                  body,
                  if (error != null) ...[
                    const SizedBox(height: 18),
                    ErrorBanner(error!),
                  ],
                ]),
              ),
            ),
          ),
        ),
      ]),
      bottomNavigationBar: SafeArea(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(20, 8, 20, 12),
          child: PrimaryButton(
            label: last ? (widget.editMode ? 'Save changes' : 'Submit application') : 'Continue',
            loading: busy,
            onPressed: _next,
          ),
        ),
      ),
    );
  }
}
