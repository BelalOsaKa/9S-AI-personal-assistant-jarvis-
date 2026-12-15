import 'package:flutter/material.dart';

/// 9S's look: near-black, warm sand, thin lines.
abstract final class Nine {
  static const bg = Color(0xFF0E0F12);
  static const side = Color(0xFF121317);
  static const panel = Color(0xFF181A1F);
  static const line = Color(0xFF282B33);
  static const text = Color(0xFFE8E6E1);
  static const muted = Color(0xFF9A9CA3);
  static const sand = Color(0xFFD9C9A3);
  static const mine = Color(0xFF24272E);
  static const danger = Color(0xFFE88A7B);
  static const good = Color(0xFF9CC5A1);

  static const arabicFonts = ['Segoe UI', 'Noto Sans Arabic', 'Noto Naskh Arabic', 'Noto Sans'];

  static ThemeData theme() {
    final scheme = ColorScheme.fromSeed(seedColor: sand, brightness: Brightness.dark).copyWith(
      primary: sand,
      onPrimary: const Color(0xFF15161A),
      surface: bg,
      onSurface: text,
      error: danger,
      outline: line,
    );
    final rounded = RoundedRectangleBorder(borderRadius: BorderRadius.circular(10));
    return ThemeData(
      colorScheme: scheme,
      scaffoldBackgroundColor: bg,
      fontFamily: 'Segoe UI',
      fontFamilyFallback: arabicFonts,
      dividerTheme: const DividerThemeData(color: line, thickness: 1, space: 1),
      filledButtonTheme: FilledButtonThemeData(style: FilledButton.styleFrom(shape: rounded)),
      outlinedButtonTheme: OutlinedButtonThemeData(
          style: OutlinedButton.styleFrom(shape: rounded, side: const BorderSide(color: line), foregroundColor: text)),
      switchTheme: SwitchThemeData(
        thumbColor: WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.selected) ? bg : muted),
        trackColor: WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.selected) ? sand : panel),
        trackOutlineColor: WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.selected) ? sand : muted),
      ),
      dialogTheme: DialogThemeData(backgroundColor: panel, shape: rounded),
      inputDecorationTheme: InputDecorationTheme(
        filled: true,
        fillColor: panel,
        hintStyle: const TextStyle(color: muted),
        border: OutlineInputBorder(borderRadius: BorderRadius.circular(12), borderSide: const BorderSide(color: line)),
        enabledBorder:
            OutlineInputBorder(borderRadius: BorderRadius.circular(12), borderSide: const BorderSide(color: line)),
        focusedBorder:
            OutlineInputBorder(borderRadius: BorderRadius.circular(12), borderSide: const BorderSide(color: sand)),
      ),
    );
  }
}

// Not U+FE00-FE2F: those are hidden characters inside emoji such as the warning sign.
final _letters = RegExp(r'[A-Za-z\u0590-\u08FF\uFB1D-\uFDFF\uFE70-\uFEFC]');
final _rtl = RegExp(r'[\u0590-\u08FF\uFB1D-\uFDFF\uFE70-\uFEFC]');

/// The first letter decides: Arabic goes right to left, everything else left to right.
TextDirection directionOf(String text) {
  final first = _letters.firstMatch(text)?.group(0);
  return first != null && _rtl.hasMatch(first) ? TextDirection.rtl : TextDirection.ltr;
}
