import 'dart:io';

/// Starts the 9S server on this computer, so nobody has to open a terminal.
class Brain {
  int? _pid;

  /// True if this app started the server, so it should also stop it.
  bool get started => _pid != null;

  static String _python(String folder) => Platform.isWindows
      ? '$folder\\.venv\\Scripts\\pythonw.exe' // the "w" version opens no window
      : '$folder/.venv/bin/python';

  static bool isBrainFolder(String folder) =>
      folder.isNotEmpty && File('$folder/nines/__main__.py').existsSync() && File(_python(folder)).existsSync();

  /// The folder from the settings, or the project this app was built in.
  static String? find(String saved) {
    if (isBrainFolder(saved)) return saved;
    var dir = File(Platform.resolvedExecutable).parent;
    for (var i = 0; i < 9; i++) {
      if (isBrainFolder(dir.path)) return dir.path;
      if (dir.parent.path == dir.path) break;
      dir = dir.parent;
    }
    return null;
  }

  Future<void> start(String folder) async {
    final process = await Process.start(_python(folder), ['-m', 'nines', '--log'],
        workingDirectory: folder, mode: ProcessStartMode.detached);
    _pid = process.pid;
  }

  void stop() {
    final pid = _pid;
    _pid = null;
    if (pid != null) Process.killPid(pid);
  }
}
