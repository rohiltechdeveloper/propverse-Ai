// ignore_for_file: use_null_aware_elements, unnecessary_underscores

import 'package:flutter/material.dart';

import '../theme.dart';

// ------------------------------------------------------------------ helpers
String fmtDate(DateTime? d) {
  if (d == null) return '-';
  const m = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  final h = d.hour % 12 == 0 ? 12 : d.hour % 12;
  final ap = d.hour >= 12 ? 'PM' : 'AM';
  return '${d.day} ${m[d.month - 1]} ${d.year}, $h:${d.minute.toString().padLeft(2, '0')} $ap';
}

String timeAgo(DateTime? d) {
  if (d == null) return '';
  final diff = DateTime.now().difference(d);
  if (diff.inMinutes < 1) return 'Just now';
  if (diff.inMinutes < 60) return '${diff.inMinutes} min ago';
  if (diff.inHours < 24) return '${diff.inHours} hr ago';
  return '${diff.inDays} d ago';
}

String money(num v) => '₹${v.toStringAsFixed(0)}';

String statusLabel(String s) => const {
      'pending': 'New',
      'accepted': 'Accepted',
      'in_progress': 'In progress',
      'completed': 'Completed',
      'cancelled': 'Cancelled',
    }[s] ??
    s;

void showSnack(BuildContext c, String m) => ScaffoldMessenger.of(c)
  ..hideCurrentSnackBar()
  ..showSnackBar(SnackBar(content: Text(m)));

// -------------------------------------------------------------------- logo
/// Propverse logo.
/// light background: assets/logo_black.png  -> falls back to assets/serviceslogo.png
/// dark background : assets/logo_white.png  -> falls back to userlogo.png on a white badge
/// (run tools/make_logo_variants.py once to generate the logo_black / logo_white files)
class AppLogo extends StatelessWidget {
  final double size;
  final bool onDark;
  const AppLogo({super.key, this.size = 44, this.onDark = false});

  Widget _icon() => Icon(Icons.home_repair_service,
      size: size * .7, color: onDark ? AppColors.white : AppColors.black);

  Widget _original() => Image.asset('assets/serviceslogo.png',
      width: size, height: size, fit: BoxFit.contain, errorBuilder: (_, __, ___) => _icon());

  @override
  Widget build(BuildContext context) {
    if (!onDark) {
      return Image.asset('assets/logo_black.png',
          width: size,
          height: size,
          fit: BoxFit.contain,
          filterQuality: FilterQuality.medium,
          errorBuilder: (_, __, ___) => _original());
    }
    return Image.asset('assets/logo_white.png',
        width: size,
        height: size,
        fit: BoxFit.contain,
        filterQuality: FilterQuality.medium,
        errorBuilder: (_, __, ___) => Container(
              width: size,
              height: size,
              padding: EdgeInsets.all(size * .1),
              decoration: BoxDecoration(
                  color: AppColors.white, borderRadius: BorderRadius.circular(size * .24)),
              child: Image.asset('assets/serviceslogo.png',
                  fit: BoxFit.contain, errorBuilder: (_, __, ___) => _icon()),
            ));
  }
}

// ------------------------------------------------------------------ widgets
class SectionHeader extends StatelessWidget {
  final String title;
  final Widget? trailing;
  const SectionHeader(this.title, {super.key, this.trailing});

  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.only(bottom: 14),
        child: Row(children: [
          Expanded(
              child: Text(title,
                  style: const TextStyle(fontSize: 19, fontWeight: FontWeight.w800, letterSpacing: -.3))),
          if (trailing != null) trailing!,
        ]),
      );
}

class AppCard extends StatelessWidget {
  final Widget child;
  final EdgeInsets padding;
  final VoidCallback? onTap;
  final Color? color;
  const AppCard({
    super.key,
    required this.child,
    this.padding = const EdgeInsets.all(16),
    this.onTap,
    this.color,
  });

  @override
  Widget build(BuildContext context) {
    final r = BorderRadius.circular(18);
    return Material(
      color: color ?? AppColors.white,
      shape: RoundedRectangleBorder(borderRadius: r, side: const BorderSide(color: AppColors.border)),
      child: InkWell(borderRadius: r, onTap: onTap, child: Padding(padding: padding, child: child)),
    );
  }
}

class IconBadge extends StatelessWidget {
  final IconData icon;
  final double size;
  final bool dark;
  const IconBadge(this.icon, {super.key, this.size = 46, this.dark = false});

  @override
  Widget build(BuildContext context) => Container(
        width: size,
        height: size,
        decoration: BoxDecoration(
          color: dark ? AppColors.black : AppColors.lightGrey,
          borderRadius: BorderRadius.circular(size * .3),
        ),
        child: Icon(icon, size: size * .5, color: dark ? AppColors.white : AppColors.black),
      );
}

class EmptyState extends StatelessWidget {
  final IconData icon;
  final String title, subtitle;
  const EmptyState({super.key, required this.icon, required this.title, required this.subtitle});

  @override
  Widget build(BuildContext context) => Center(
        child: Padding(
          padding: const EdgeInsets.all(32),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            Container(
              width: 84,
              height: 84,
              decoration: const BoxDecoration(color: AppColors.lightGrey, shape: BoxShape.circle),
              child: Icon(icon, size: 36, color: AppColors.darkGrey),
            ),
            const SizedBox(height: 18),
            Text(title, style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w800)),
            const SizedBox(height: 6),
            Text(subtitle,
                textAlign: TextAlign.center, style: const TextStyle(color: AppColors.grey, height: 1.4)),
          ]),
        ),
      );
}

class StatusChip extends StatelessWidget {
  final String status;
  final bool onDark;
  const StatusChip(this.status, {super.key, this.onDark = false});

  @override
  Widget build(BuildContext context) {
    Color bg, fg;
    switch (status) {
      case 'completed':
        bg = AppColors.black;
        fg = AppColors.white;
        break;
      case 'in_progress':
        bg = AppColors.darkGrey;
        fg = AppColors.white;
        break;
      case 'accepted':
        bg = AppColors.white;
        fg = AppColors.black;
        break;
      case 'cancelled':
        bg = AppColors.lightGrey;
        fg = AppColors.grey;
        break;
      default:
        bg = AppColors.lightGrey;
        fg = AppColors.darkGrey;
    }
    if (onDark) {
      bg = AppColors.white;
      fg = AppColors.black;
    }
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(20),
        border: status == 'accepted' && !onDark ? Border.all(color: AppColors.black, width: 1.2) : null,
      ),
      child: Row(mainAxisSize: MainAxisSize.min, children: [
        if (status == 'completed' && !onDark) ...[
          Icon(Icons.check_rounded, size: 13, color: fg),
          const SizedBox(width: 3),
        ],
        Text(statusLabel(status),
            style: TextStyle(
                fontSize: 11.5,
                fontWeight: FontWeight.w800,
                color: fg,
                decoration: status == 'cancelled' ? TextDecoration.lineThrough : null)),
      ]),
    );
  }
}

/// Primary button with a loading spinner.
class PrimaryButton extends StatelessWidget {
  final String label;
  final VoidCallback? onPressed;
  final bool loading;
  const PrimaryButton({super.key, required this.label, this.onPressed, this.loading = false});

  @override
  Widget build(BuildContext context) => FilledButton(
        onPressed: loading ? null : onPressed,
        child: loading
            ? const SizedBox(
                height: 22,
                width: 22,
                child: CircularProgressIndicator(strokeWidth: 2.2, color: AppColors.white))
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
          color: AppColors.lightGrey,
          borderRadius: BorderRadius.circular(12),
          border: Border.all(color: AppColors.black),
        ),
        child: Row(children: [
          const Icon(Icons.error_outline_rounded, size: 18),
          const SizedBox(width: 8),
          Expanded(child: Text(text, style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600))),
        ]),
      );
}
