import 'package:flutter/material.dart';

import 'hud.dart';

/// 9S's look: black glass, amber light, thin lines.
abstract final class Nine {
  static const bg = Color(0xFF050302);
  static const side = Color(0xFF0A0604);
  static const panel = Color(0xFF150D07);
  static const line = Color(0xFF3D2715);
  static const text = Color(0xFFF7EBDD);
  static const muted = Color(0xFFB59678);
  static const sand = Color(0xFFFFAA45);
  static const mine = Color(0xFF2B1A0C);
  static const danger = Color(0xFFFF7A66);
  static const good = Color(0xFF9FD6A4);

  static const arabicFonts = ['Segoe UI', 'Noto Sans Arabic', 'Noto Naskh Arabic', 'Noto Sans'];

  static ThemeData theme() {
    final scheme = ColorScheme.fromSeed(seedColor: sand, brightness: Brightness.dark).copyWith(
      primary: sand,
      onPrimary: const Color(0xFF1A0E04),
      surface: bg,
      onSurface: text,
      error: danger,
      outline: line,
    );
    const rounded = CutCorners(cut: 8);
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
      dialogTheme: const DialogThemeData(backgroundColor: panel, shape: CutCorners(cut: 14, side: BorderSide(color: line))),
      inputDecorationTheme: InputDecorationTheme(
        filled: true,
        fillColor: panel,
        hintStyle: const TextStyle(color: muted),
        border: OutlineInputBorder(borderRadius: BorderRadius.circular(4), borderSide: const BorderSide(color: line)),
        enabledBorder:
            OutlineInputBorder(borderRadius: BorderRadius.circular(4), borderSide: const BorderSide(color: line)),
        focusedBorder:
            OutlineInputBorder(borderRadius: BorderRadius.circular(4), borderSide: const BorderSide(color: sand)),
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
