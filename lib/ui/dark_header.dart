import 'package:flutter/material.dart';

import '../theme.dart';

/// Black rounded header, same style as the login screen.
class DarkHeader extends StatelessWidget {
  final String title, subtitle;
  final IconData icon;
  final Widget? action; // replaces the icon circle
  const DarkHeader(this.title, this.subtitle, this.icon, {super.key, this.action});

  @override
  Widget build(BuildContext context) => Container(
        padding: EdgeInsets.fromLTRB(24, MediaQuery.paddingOf(context).top + 24, 24, 30),
        decoration: const BoxDecoration(
          color: AppColors.black,
          borderRadius: BorderRadius.vertical(bottom: Radius.circular(32)),
        ),
        child: Row(children: [
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(title,
                  style: const TextStyle(
                      color: AppColors.white, fontSize: 26, fontWeight: FontWeight.w800, letterSpacing: -.6)),
              const SizedBox(height: 6),
              Text(subtitle, style: const TextStyle(color: AppColors.onDarkMuted)),
            ]),
          ),
          const SizedBox(width: 12),
          action ?? CircleAvatar(
              radius: 26,
              backgroundColor: AppColors.white,
              child: Icon(icon, color: AppColors.black)),
        ]),
      );
}
