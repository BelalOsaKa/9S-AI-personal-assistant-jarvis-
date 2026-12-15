import 'dart:convert';
import 'dart:io';

/// The app's own settings, in a small file in the user's profile.
class AppSettings {
  AppSettings(this._file);

  static const localAddress = 'http://localhost:8909';

  /// %APPDATA%\9S on Windows, ~/.config/9s on Linux.
  static AppSettings load([File? file]) {
    final env = Platform.environment;
    final path = Platform.isWindows
        ? '${env['APPDATA']}\\9S\\settings.json'
        : '${env['XDG_CONFIG_HOME'] ?? '${env['HOME']}/.config'}/9s/settings.json';
    final settings = AppSettings(file ?? File(path));
    try {
      // PowerShell may add a byte-order mark when the installer writes this file.
      final text = settings._file.readAsStringSync().replaceFirst('﻿', '');
      final data = jsonDecode(text) as Map<String, dynamic>;
      settings
        ..address = data['address'] as String? ?? localAddress
        ..password = data['password'] as String? ?? ''
        ..brainFolder = data['brainFolder'] as String? ?? ''
        ..wakeWord = data['wakeWord'] as bool? ?? false
        ..speakAnswers = data['speakAnswers'] as bool? ?? true
        ..lastSeen = data['lastSeen'] as int? ?? 0;
    } on Exception catch (_) {
      // First start, or a damaged file: use the defaults.
    } on TypeError catch (_) {}
    return settings;
  }

  final File _file;
  String address = localAddress;
  String password = '';
  String brainFolder = ''; // where the 9S project is, if it runs on this computer
  bool wakeWord = false; // listen for "9S" all the time
  bool speakAnswers = true; // read the answer aloud when the question was spoken
  int lastSeen = 0; // newest message this device has shown

  void save() {
    try {
      _file.parent.createSync(recursive: true);
      _file.writeAsStringSync(jsonEncode({
        'address': address,
        'password': password,
        'brainFolder': brainFolder,
        'wakeWord': wakeWord,
        'speakAnswers': speakAnswers,
        'lastSeen': lastSeen,
      }));
    } on FileSystemException catch (_) {
      // The app still works, it just forgets these settings.
    }
  }
}
