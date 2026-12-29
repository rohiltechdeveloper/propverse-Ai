import 'package:flutter/material.dart';
import 'theme.dart';

// ------------------------------------------------------------------ helpers
String errText(Object e) => e.toString().replaceFirst('Exception: ', '');

void snack(BuildContext context, String msg) {
  ScaffoldMessenger.of(context)
    ..hideCurrentSnackBar()
    ..showSnackBar(SnackBar(content: Text(msg)));
}

String statusLabel(String s) => switch (s) {
      'open' => 'OPEN',
      'assigned' => 'ACCEPTED',
      'in_progress' => 'IN PROGRESS',
      'completed' => 'COMPLETED',
      'cancelled' => 'CANCELLED',
      _ => s.toUpperCase(),
    };

bool isFilledStatus(String s) => s == 'in_progress' || s == 'completed';

String slotLabel(String? s) => switch (s) {
      'morning' => 'Morning (9-12)',
      'afternoon' => 'Afternoon (12-4)',
      'evening' => 'Evening (4-8)',
      _ => '',
    };

String fmtDate(String? iso) {
  if (iso == null || iso.length < 10) return '';
  const months = [
    'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
    'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'
  ];
  final m = int.tryParse(iso.substring(5, 7)) ?? 1;
  final idx = (m >= 1 && m <= 12) ? m - 1 : 0;
  return '${iso.substring(8, 10)} ${months[idx]} ${iso.substring(0, 4)}';
}

String scheduleText(Map j) {
  final d = fmtDate(j['scheduled_date']?.toString());
  if (d.isEmpty) return '';
  final s = slotLabel(j['time_slot']?.toString());
  return s.isEmpty ? d : '$d  •  $s';
}

// ------------------------------------------------------------------- brand
/// Propverse Services logo. white: true -> for black backgrounds.
class AppLogo extends StatelessWidget {
  final double size;
  final bool white;
  const AppLogo({super.key, this.size = 64, this.white = false});

  @override
  Widget build(BuildContext context) => Image.asset(
        white ? 'assets/images/logo_white.png' : 'assets/images/logo_black.png',
        width: size,
        height: size,
        fit: BoxFit.contain,
        filterQuality: FilterQuality.medium,
      );
}

// ---------------------------------------------------------------- widgets
class Pill extends StatelessWidget {
  final String text;
  final bool filled;
  const Pill(this.text, {super.key, this.filled = false});

  @override
  Widget build(BuildContext context) => Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
        decoration: BoxDecoration(
          color: filled ? AppColors.black : AppColors.white,
          border: Border.all(color: AppColors.black),
          borderRadius: BorderRadius.circular(20),
        ),
        child: Text(text,
            style: TextStyle(
                fontSize: 10.5,
                fontWeight: FontWeight.w700,
                letterSpacing: 0.3,
                color: filled ? AppColors.white : AppColors.black)),
      );
}

class InfoRow extends StatelessWidget {
  final IconData icon;
  final String text;
  final bool bold;
  const InfoRow(this.icon, this.text, {super.key, this.bold = false});

  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.only(top: 10),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Padding(
              padding: const EdgeInsets.only(top: 1),
              child: Icon(icon, size: 16, color: AppColors.darkGrey),
            ),
            const SizedBox(width: 8),
            Expanded(
              child: SelectableText(text,
                  style: TextStyle(
                      fontSize: 13.5,
                      height: 1.3,
                      color: AppColors.darkGrey,
                      fontWeight: bold ? FontWeight.w700 : FontWeight.w400)),
            ),
          ],
        ),
      );
}

class StarRow extends StatelessWidget {
  final int rating;
  final double size;
  const StarRow(this.rating, {super.key, this.size = 16});

  @override
  Widget build(BuildContext context) => Row(
        mainAxisSize: MainAxisSize.min,
        children: List.generate(
            5,
            (i) => Icon(i < rating ? Icons.star : Icons.star_border,
                size: size, color: AppColors.black)),
      );
}

class AppButton extends StatelessWidget {
  final String label;
  final VoidCallback? onPressed;
  final bool loading;
  const AppButton(
      {super.key, required this.label, this.onPressed, this.loading = false});

  @override
  Widget build(BuildContext context) => ElevatedButton(
        onPressed: loading ? null : onPressed,
        child: loading
            ? const SizedBox(
                height: 22,
                width: 22,
                child: CircularProgressIndicator(
                    strokeWidth: 2.4, color: AppColors.white))
            : Text(label),
      );
}

class ErrorBanner extends StatelessWidget {
  final String text;
  const ErrorBanner(this.text, {super.key});

  @override
  Widget build(BuildContext context) => Container(
        padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(
          color: AppColors.white,
          border: Border.all(color: AppColors.black),
          borderRadius: BorderRadius.circular(12),
        ),
        child: Row(children: [
          const Icon(Icons.error_outline, size: 18),
          const SizedBox(width: 8),
          Expanded(
              child: Text(text,
                  style: const TextStyle(
                      fontSize: 13, fontWeight: FontWeight.w600))),
        ]),
      );
}

class EmptyState extends StatelessWidget {
  final IconData icon;
  final String text;
  final String? subtitle;
  const EmptyState(this.icon, this.text, {super.key, this.subtitle});

  @override
  Widget build(BuildContext context) => Center(
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 32),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Container(
                width: 84,
                height: 84,
                decoration: BoxDecoration(
                  color: AppColors.white,
                  shape: BoxShape.circle,
                  border: Border.all(color: AppColors.border),
                ),
                child: Icon(icon, size: 38, color: AppColors.mid),
              ),
              const SizedBox(height: 16),
              Text(text,
                  textAlign: TextAlign.center,
                  style: const TextStyle(
                      fontSize: 16, fontWeight: FontWeight.w700)),
              if (subtitle != null) ...[
                const SizedBox(height: 6),
                Text(subtitle!,
                    textAlign: TextAlign.center,
                    style:
                        const TextStyle(fontSize: 13, color: AppColors.grey)),
              ],
            ],
          ),
        ),
      );
}

class SectionTitle extends StatelessWidget {
  final String text;
  const SectionTitle(this.text, {super.key});

  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.only(bottom: 12),
        child: Text(text,
            style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w800)),
      );
}

/// White rounded block with a title, used in forms.
class FormSection extends StatelessWidget {
  final String title;
  final Widget child;
  const FormSection({super.key, required this.title, required this.child});

  @override
  Widget build(BuildContext context) => Container(
        width: double.infinity,
        margin: const EdgeInsets.only(bottom: 14),
        padding: const EdgeInsets.all(16),
        decoration: BoxDecoration(
          color: AppColors.white,
          borderRadius: BorderRadius.circular(18),
          border: Border.all(color: AppColors.border),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(title,
                style:
                    const TextStyle(fontSize: 14.5, fontWeight: FontWeight.w800)),
            const SizedBox(height: 12),
            child,
          ],
        ),
      );
}

class InitialAvatar extends StatelessWidget {
  final String name;
  final double radius;
  final bool dark;
  const InitialAvatar(this.name,
      {super.key, this.radius = 20, this.dark = true});

  @override
  Widget build(BuildContext context) {
    final t = name.trim();
    return CircleAvatar(
      radius: radius,
      backgroundColor: dark ? AppColors.black : AppColors.white,
      child: Text(t.isEmpty ? '?' : t[0].toUpperCase(),
          style: TextStyle(
              fontSize: radius * 0.9,
              fontWeight: FontWeight.w700,
              color: dark ? AppColors.white : AppColors.black)),
    );
  }
}

/// Placed -> Assigned -> Working -> Done
class ProgressTracker extends StatelessWidget {
  final String status;
  const ProgressTracker(this.status, {super.key});

  static const labels = ['Placed', 'Assigned', 'Working', 'Done'];

  int get index => switch (status) {
        'open' => 0,
        'assigned' => 1,
        'in_progress' => 2,
        'completed' => 3,
        _ => 0,
      };

  @override
  Widget build(BuildContext context) {
    final idx = index;
    return Row(
      children: List.generate(4, (i) {
        final reached = i <= idx;
        return Expanded(
          child: Column(children: [
            Row(children: [
              Expanded(
                child: Container(
                    height: 2,
                    color: i == 0
                        ? Colors.transparent
                        : (i <= idx ? AppColors.black : AppColors.border)),
              ),
              Container(
                width: 20,
                height: 20,
                decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  color: reached ? AppColors.black : AppColors.white,
                  border: Border.all(
                      color: reached ? AppColors.black : AppColors.mid,
                      width: 1.5),
                ),
                child: reached
                    ? const Icon(Icons.check, size: 12, color: AppColors.white)
                    : null,
              ),
              Expanded(
                child: Container(
                    height: 2,
                    color: i == 3
                        ? Colors.transparent
                        : (i < idx ? AppColors.black : AppColors.border)),
              ),
            ]),
            const SizedBox(height: 6),
            Text(labels[i],
                style: TextStyle(
                    fontSize: 11,
                    fontWeight: reached ? FontWeight.w700 : FontWeight.w500,
                    color: reached ? AppColors.black : AppColors.grey)),
          ]),
        );
      }),
    );
  }
}
