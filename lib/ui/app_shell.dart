// ignore_for_file: unnecessary_underscores

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../theme.dart';

class NavTab {
  final IconData icon, activeIcon;
  final String label;
  final Widget page;
  final ValueNotifier<int>? badge; // shows a count bubble when > 0
  const NavTab(this.icon, this.activeIcon, this.label, this.page, {this.badge});
}

/// Raised round button in the middle of the bar (quick action).
class CenterAction {
  final IconData icon;
  final String label;
  final void Function(BuildContext context) onTap;
  const CenterAction({required this.icon, required this.label, required this.onTap});
}

/// App frame with a floating black navigation bar:
/// sliding white indicator, icon + label, count badge, optional raised center button.
/// Switch tabs from anywhere:  AppShell.tab.value = 1;
class AppShell extends StatefulWidget {
  static final ValueNotifier<int> tab = ValueNotifier<int>(0);
  final List<NavTab> tabs;
  final CenterAction? center;
  const AppShell({super.key, required this.tabs, this.center});

  @override
  State<AppShell> createState() => _AppShellState();
}

class _AppShellState extends State<AppShell> {
  @override
  void initState() {
    super.initState();
    AppShell.tab.value = 0;
  }

  @override
  Widget build(BuildContext context) {
    final tabs = widget.tabs;
    final center = widget.center;
    final slots = tabs.length + (center != null ? 1 : 0);
    final half = tabs.length ~/ 2; // center sits after this many tabs
    int slotOf(int i) => (center != null && i >= half) ? i + 1 : i;

    return ValueListenableBuilder<int>(
      valueListenable: AppShell.tab,
      builder: (context, index, _) => Scaffold(
        body: IndexedStack(index: index, children: [for (final t in tabs) t.page]),
        bottomNavigationBar: SafeArea(
          top: false,
          minimum: const EdgeInsets.fromLTRB(16, 0, 16, 10),
          child: SizedBox(
            height: center != null ? 88 : 68,
            child: LayoutBuilder(builder: (context, cons) {
              const pad = 6.0;
              const barH = 68.0;
              final slotW = (cons.maxWidth - pad * 2) / slots;
              return Stack(clipBehavior: Clip.none, children: [
                // bar
                Positioned(
                  left: 0,
                  right: 0,
                  bottom: 0,
                  height: barH,
                  child: DecoratedBox(
                    decoration: BoxDecoration(
                      color: AppColors.black,
                      borderRadius: BorderRadius.circular(28),
                      boxShadow: const [
                        BoxShadow(color: Color(0x40000000), blurRadius: 28, offset: Offset(0, 10)),
                      ],
                    ),
                  ),
                ),
                // sliding indicator
                AnimatedPositioned(
                  duration: const Duration(milliseconds: 320),
                  curve: Curves.easeOutCubic,
                  left: pad + slotOf(index) * slotW + 4,
                  bottom: pad,
                  width: slotW - 8,
                  height: barH - pad * 2,
                  child: DecoratedBox(
                    decoration: BoxDecoration(
                        color: AppColors.white, borderRadius: BorderRadius.circular(22)),
                  ),
                ),
                // tabs
                for (var i = 0; i < tabs.length; i++)
                  Positioned(
                    left: pad + slotOf(i) * slotW,
                    bottom: pad,
                    width: slotW,
                    height: barH - pad * 2,
                    child: _NavItem(
                      tab: tabs[i],
                      selected: i == index,
                      onTap: () {
                        if (i != index) HapticFeedback.selectionClick();
                        AppShell.tab.value = i;
                      },
                    ),
                  ),
                // raised center button
                if (center != null)
                  Positioned(
                    left: pad + half * slotW + (slotW - 64) / 2,
                    top: 0,
                    width: 64,
                    height: 64,
                    child: Semantics(
                      button: true,
                      label: center.label,
                      child: GestureDetector(
                        onTap: () {
                          HapticFeedback.mediumImpact();
                          center.onTap(context);
                        },
                        child: Container(
                          padding: const EdgeInsets.all(6),
                          decoration: const BoxDecoration(
                            color: AppColors.white,
                            shape: BoxShape.circle,
                            boxShadow: [
                              BoxShadow(color: Color(0x33000000), blurRadius: 14, offset: Offset(0, 5)),
                            ],
                          ),
                          child: Container(
                            decoration: const BoxDecoration(
                                color: AppColors.black, shape: BoxShape.circle),
                            child: Icon(center.icon, color: AppColors.white, size: 28),
                          ),
                        ),
                      ),
                    ),
                  ),
              ]);
            }),
          ),
        ),
      ),
    );
  }
}

class _NavItem extends StatelessWidget {
  final NavTab tab;
  final bool selected;
  final VoidCallback onTap;
  const _NavItem({required this.tab, required this.selected, required this.onTap});

  @override
  Widget build(BuildContext context) {
    final color = selected ? AppColors.black : AppColors.onDarkMuted;
    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTap: onTap,
      child: Column(mainAxisAlignment: MainAxisAlignment.center, children: [
        Stack(clipBehavior: Clip.none, children: [
          AnimatedScale(
            scale: selected ? 1.08 : 1,
            duration: const Duration(milliseconds: 220),
            child: Icon(selected ? tab.activeIcon : tab.icon, size: 23, color: color),
          ),
          if (tab.badge != null)
            Positioned(
              right: -10,
              top: -6,
              child: ValueListenableBuilder<int>(
                valueListenable: tab.badge!,
                builder: (_, v, __) => v <= 0
                    ? const SizedBox.shrink()
                    : Container(
                        constraints: const BoxConstraints(minWidth: 16, minHeight: 16),
                        padding: const EdgeInsets.symmetric(horizontal: 4),
                        alignment: Alignment.center,
                        decoration: BoxDecoration(
                          color: selected ? AppColors.black : AppColors.white,
                          borderRadius: BorderRadius.circular(10),
                        ),
                        child: Text(v > 9 ? '9+' : '$v',
                            style: TextStyle(
                                fontSize: 9.5,
                                fontWeight: FontWeight.w800,
                                color: selected ? AppColors.white : AppColors.black)),
                      ),
              ),
            ),
        ]),
        const SizedBox(height: 3),
        Text(tab.label,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: TextStyle(
                fontSize: 10.5,
                fontWeight: selected ? FontWeight.w800 : FontWeight.w600,
                color: color)),
      ]),
    );
  }
}
