import 'dart:io';

import 'package:flutter/services.dart';

/// The parts only the operating system can do: tray icon, notifications, starting with
/// Windows. The Windows side is in windows/runner/shell.cpp.
class Shell {
  static const _channel = MethodChannel('nines/shell');

  /// Called when Quit is chosen in the tray menu.
  Future<void> Function()? onQuit;

  void listen() {
    _channel.setMethodCallHandler((call) async {
      if (call.method == 'quit') {
        await onQuit?.call();
        await exit();
      }
    });
  }

  Future<T?> _call<T>(String method, [Object? args]) async {
    try {
      return await _channel.invokeMethod<T>(method, args);
    } on MissingPluginException {
      return null; // not built for this system yet
    } on PlatformException {
      return null;
    }
  }

  Future<void> notify(String title, String text) => _call('notify', {'title': title, 'text': text});

  bool get canStartWithSystem => Platform.isWindows;
  Future<bool> startsWithSystem() async => await _call<bool>('getAutostart') ?? false;
  Future<bool> setStartsWithSystem(bool on) async => await _call<bool>('setAutostart', on) ?? false;

  /// Opens a web link in the browser. Anything that isn't a web link is refused.
  Future<void> openLink(String link) async {
    final uri = Uri.tryParse(link);
    if (uri == null || uri.host.isEmpty || !(uri.isScheme('http') || uri.isScheme('https'))) return;
    if (Platform.isLinux) {
      await Process.start('xdg-open', [uri.toString()], mode: ProcessStartMode.detached);
    } else {
      await _call('openLink', uri.toString());
    }
  }

  /// Leaves 9S's own windows out of pictures of the screen, so 9S sees what is behind them.
  Future<void> leaveOutOfPictures(bool on) => _call('leaveOutOfPictures', on);

  Future<void> showWindow() => _call('showWindow');
  Future<void> exit() => _call('exit');
}
