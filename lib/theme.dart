import 'package:flutter/material.dart';

class AppColors {
  static const bg = Color(0xFFF6F6F6);
  static const mid = Color(0xFFBDBDBD);
  static const black = Color(0xFF0B0B0C);
  static const white = Color(0xFFFFFFFF);
  static const grey = Color(0xFF8E8E93);
  static const darkGrey = Color(0xFF3A3A3C);
  static const lightGrey = Color(0xFFF4F4F5);
  static const border = Color(0xFFE6E6E8);
  static const onDarkMuted = Color(0xFFB5B5BA);
}

final ThemeData appTheme = _build();

ThemeData _build() {
  const scheme = ColorScheme.light(
    primary: AppColors.black,
    onPrimary: AppColors.white,
    secondary: AppColors.darkGrey,
    onSecondary: AppColors.white,
    surface: AppColors.white,
    onSurface: AppColors.black,
    onSurfaceVariant: AppColors.grey,
    outline: AppColors.border,
    outlineVariant: AppColors.border,
    primaryContainer: AppColors.lightGrey,
    onPrimaryContainer: AppColors.black,
    error: Color(0xFFB3261E),
  );
  final base = ThemeData(useMaterial3: true, colorScheme: scheme);
  final r14 = RoundedRectangleBorder(borderRadius: BorderRadius.circular(14));
  OutlineInputBorder ib(Color c, [double w = 0]) => OutlineInputBorder(
      borderRadius: BorderRadius.circular(14),
      borderSide: w == 0 ? BorderSide.none : BorderSide(color: c, width: w));

  return base.copyWith(
    scaffoldBackgroundColor: AppColors.white,
    textTheme: base.textTheme.apply(bodyColor: AppColors.black, displayColor: AppColors.black),
    splashFactory: InkRipple.splashFactory,
    appBarTheme: const AppBarTheme(
      backgroundColor: AppColors.white,
      foregroundColor: AppColors.black,
      surfaceTintColor: Colors.transparent,
      scrolledUnderElevation: 0,
      elevation: 0,
      centerTitle: false,
      titleTextStyle: TextStyle(
          fontSize: 20, fontWeight: FontWeight.w800, color: AppColors.black, letterSpacing: -0.3),
    ),
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      fillColor: AppColors.lightGrey,
      hintStyle: const TextStyle(color: AppColors.grey, fontWeight: FontWeight.w400),
      contentPadding: const EdgeInsets.symmetric(horizontal: 18, vertical: 16),
      border: ib(AppColors.lightGrey),
      enabledBorder: ib(AppColors.lightGrey),
      focusedBorder: ib(AppColors.black, 1.4),
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(
        backgroundColor: AppColors.black,
        foregroundColor: AppColors.white,
        disabledBackgroundColor: AppColors.border,
        minimumSize: const Size.fromHeight(54),
        shape: r14,
        textStyle: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
      ),
    ),
    elevatedButtonTheme: ElevatedButtonThemeData(
      style: ElevatedButton.styleFrom(
        backgroundColor: AppColors.black,
        foregroundColor: AppColors.white,
        minimumSize: const Size.fromHeight(54),
        shape: r14,
        elevation: 0,
        textStyle: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
      ),
    ),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: OutlinedButton.styleFrom(
        foregroundColor: AppColors.black,
        minimumSize: const Size.fromHeight(52),
        shape: r14,
        side: const BorderSide(color: AppColors.border, width: 1.2),
        textStyle: const TextStyle(fontSize: 15, fontWeight: FontWeight.w700),
      ),
    ),
    textButtonTheme: TextButtonThemeData(
      style: TextButton.styleFrom(
        foregroundColor: AppColors.black,
        textStyle: const TextStyle(fontWeight: FontWeight.w700),
      ),
    ),
    cardTheme: CardThemeData(
      color: AppColors.white,
      elevation: 0,
      margin: EdgeInsets.zero,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(18),
        side: const BorderSide(color: AppColors.border),
      ),
    ),
    chipTheme: ChipThemeData(
      backgroundColor: AppColors.lightGrey,
      selectedColor: AppColors.black,
      labelStyle: const TextStyle(fontWeight: FontWeight.w600, color: AppColors.black),
      secondaryLabelStyle: const TextStyle(fontWeight: FontWeight.w600, color: AppColors.white),
      side: BorderSide.none,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
    ),
    dividerTheme: const DividerThemeData(color: AppColors.border, thickness: 1, space: 1),
    dialogTheme: DialogThemeData(
      backgroundColor: AppColors.white,
      surfaceTintColor: Colors.transparent,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(22)),
      titleTextStyle: const TextStyle(
          fontSize: 18, fontWeight: FontWeight.w800, color: AppColors.black),
    ),
    bottomSheetTheme: const BottomSheetThemeData(
      backgroundColor: AppColors.white,
      surfaceTintColor: Colors.transparent,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.vertical(top: Radius.circular(26))),
    ),
    snackBarTheme: SnackBarThemeData(
      backgroundColor: AppColors.black,
      contentTextStyle: const TextStyle(color: AppColors.white, fontWeight: FontWeight.w600),
      behavior: SnackBarBehavior.floating,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
    ),
    progressIndicatorTheme: const ProgressIndicatorThemeData(color: AppColors.black),
  );
}
