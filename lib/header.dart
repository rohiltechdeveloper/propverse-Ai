import 'package:flutter/material.dart';

import 'theme.dart';

class DarkHeader extends StatelessWidget {
  const DarkHeader(this.title, this.subtitle, {super.key, this.icon = Icons.handshake});
  final String title, subtitle;
  final IconData icon;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: double.infinity,
      padding: EdgeInsets.fromLTRB(24, MediaQuery.paddingOf(context).top + 28, 24, 28),
      decoration: const BoxDecoration(
        color: AppColors.black,
        borderRadius: BorderRadius.vertical(bottom: Radius.circular(28)),
      ),
      child: Row(children: [
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(title,
                style: const TextStyle(
                    color: AppColors.white, fontSize: 24, fontWeight: FontWeight.w800)),
            const SizedBox(height: 6),
            Text(subtitle, style: const TextStyle(color: AppColors.onDarkMuted)),
          ]),
        ),
        CircleAvatar(
            radius: 26,
            backgroundColor: AppColors.white,
            child: Icon(icon, color: AppColors.black)),
      ]),
    );
  }
}
