import 'dart:async';
import 'dart:io';
import 'dart:math';

import 'package:flutter/foundation.dart';

import 'api.dart';
import 'brain.dart';
import 'settings.dart';
import 'shell.dart';

enum Link { connecting, waking, online, offline, locked }

/// Everything the screens show. Keeps this device in step with 9S, and so with the others.
class NinesStore extends ChangeNotifier {
  NinesStore(this.settings, this.shell, {Brain? brain, NinesApi Function(AppSettings)? connect})
      : brain = brain ?? Brain(),
        _connect = connect ?? ((s) => NinesApi(s.address, s.password));

  static const syncEvery = Duration(seconds: 4);
  static const retryEvery = Duration(seconds: 3);
  static const wakeTime = Duration(seconds: 60);

  final AppSettings settings;
  final Shell shell;
  final Brain brain;
  final NinesApi Function(AppSettings) _connect;

  late NinesApi api;
  Link link = Link.connecting;
  String problem = '';
  List<String> providers = [];
  bool thinking = false;

  /// The tool 9S is using for the answer it is working on.
  String activity = '';
  bool driving = false; // 9S is using the mouse and keyboard
  String step = ''; // what it does there, in words

  /// For the character on the desktop.
  /// Shows a notification; false if it can't now, and then Windows shows it.
  Future<bool> Function(String text)? onNotification;
  void Function(String question, ChatReply reply)? onAnswer;

  /// Orders for the character itself. Returns its answer, or null if the text is something else.
  String? Function(String text)? onOrder;

  List<Message> _shared = []; // the same on every device
  List<Message> _local = []; // not saved by 9S: commands, errors, the message being sent
  double _since = 0;
  int _lastId = 0;
  Timer? _timer;
  DateTime? _wakeUntil;
  bool _syncing = false;
  int _generation = 0; // goes up with every new connection, so late answers are ignored

  List<Message> get messages => [..._shared, ..._local]..sort((a, b) => a.created.compareTo(b.created));

  /// 9S waits for a yes or no. It says so itself, because a reminder may have come after the question.
  bool get asksForYes => !thinking && waiting.isNotEmpty;

  /// What it does after a yes, in words.
  List<String> waiting = const [];

  /// The message with the question, if it is still here. Only 9S's own code writes lines starting with this.
  Message? get question =>
      messages.where((m) => m.role == 'assistant' && m.text.contains('\n▸ ⏳ ')).lastOrNull;

  void start() {
    _generation++;
    _timer?.cancel();
    _shared = [];
    _local = [];
    _lastId = 0;
    _since = 0;
    waiting = const [];
    _wakeUntil = null;
    api = _connect(settings);
    _set(Link.connecting);
    unawaited(_tick());
  }

  /// Use new settings from the settings page.
  void reconnect() {
    api.close();
    start();
  }

  void _set(Link value, [String why = '']) {
    link = value;
    problem = why;
    notifyListeners();
  }

  @visibleForTesting
  bool get goesOnAsking => _timer?.isActive ?? false;

  Future<void> _tick() async {
    final generation = _generation;
    _timer?.cancel();
    try {
      if (link != Link.online) {
        providers = await api.status();
        if (generation != _generation) return;
        await sync();
        if (generation != _generation) return;
        _wakeUntil = null;
        _set(Link.online);
      } else {
        await sync();
      }
    } on ApiException catch (e) {
      if (generation != _generation) return;
      _set(e.wrongPassword ? Link.locked : Link.offline, e.message);
    } on Exception catch (e) {
      if (generation != _generation) return;
      await _unreachable(e);
    } on Error catch (e) {
      // An answer in a form this version doesn't know. It must go on asking, or it would stay deaf until a restart.
      if (generation != _generation) return;
      _set(Link.offline, "9S answered in a way this app doesn't understand ($e). Install the newest version.");
    }
    if (generation != _generation) return;
    _timer = Timer(link == Link.online ? syncEvery : retryEvery, () => unawaited(_tick()));
  }

  /// If 9S belongs on this computer and isn't running, start it.
  Future<void> _unreachable(Exception error) async {
    final now = DateTime.now();
    if (_wakeUntil != null) {
      if (now.isBefore(_wakeUntil!)) return;
      return _set(Link.offline, "9S didn't start. The file data\\9s.log in its folder says why.");
    }
    if (isThisComputer(api.base) && error is SocketException) {
      final folder = Brain.find(settings.brainFolder);
      if (folder == null) {
        return _set(Link.offline, "I can't find the 9S folder. Choose it in Settings.");
      }
      _wakeUntil = now.add(wakeTime);
      _set(Link.waking);
      try {
        await brain.start(folder);
      } on ProcessException catch (e) {
        _set(Link.offline, "9S couldn't be started: ${e.message}");
      }
      return;
    }
    _set(Link.offline, "Can't reach 9S at ${api.base.host}. Trying again…");
  }

  /// Get what is new. Also called right after sending, so the answer appears at once.
  Future<void> sync() async {
    if (_syncing) return;
    _syncing = true;
    final generation = _generation;
    try {
      final first = _lastId == 0;
      final result = await api.sync(_lastId);
      if (generation != _generation) return;
      var changed = !listEquals(waiting, result.waiting ?? const []);
      waiting = result.waiting ?? const [];
      final last = result.last;
      if (last != null && settings.lastSeen > max(last, 1)) {
        // An older copy of its memory was put back, so its numbers start lower again.
        settings
          ..lastSeen = max(last, 1)
          ..save();
      }
      if (last != null && _lastId > last) {
        _lastId = 0;
        _since = 0;
        _shared = [];
        notifyListeners();
        return; // the next time gets everything
      }
      if (result.since > _since) {
        // Someone pressed "New chat", here or on another device.
        _since = result.since;
        changed = _shared.isNotEmpty || _local.isNotEmpty;
        _shared = _shared.where((m) => m.created > _since).toList();
        if (!first) _local = _local.where((m) => m.created > _since).toList();
      }
      for (final m in result.messages) {
        if (m.id <= _lastId) continue;
        _shared.add(m);
        _lastId = m.id;
        changed = true;
        // lastSeen is 0 on a new device: don't replay old reminders there.
        if (m.isReminder && settings.lastSeen > 0 && m.id > settings.lastSeen) {
          unawaited(_notify(m.text));
        }
      }
      if (_lastId > settings.lastSeen || settings.lastSeen == 0) {
        final seen = _lastId > 0 ? _lastId : 1;
        if (seen != settings.lastSeen) {
          settings
            ..lastSeen = seen
            ..save();
        }
      }
      if (changed) notifyListeners();
    } finally {
      _syncing = false;
    }
  }

  static final _aboutScreen = RegExp(r'\b(screen|this|that|here|see|look)\b|شاش|قدامي|ده|دي|شايف|شوف|بص', caseSensitive: false);
  static final _screenshot = RegExp(r'screen ?shot|سكرين|صور', caseSensitive: false); // the owner's own pictures show everything

  Future<void> _notify(String text) async {
    if (await onNotification?.call(text) != true) await shell.notify('9S', text);
  }

  /// The owner clicked or called 9S while it works in a window.
  Future<void> stopWork() async {
    try {
      await api.stopWork();
    } on Exception {
      // Esc and the mouse stop it too.
    }
  }

  Future<void> _watchActivity() async {
    if (_watching) return;
    _watching = true;
    try {
      final now = await api.activity();
      if (!thinking) return;
      if (now.driving && !driving) unawaited(shell.leaveOutOfPictures(true));
      final words = now.step.isEmpty && now.driving ? step : now.step; // between two steps, the last one stays
      if ((now.tool, now.driving, words) == (activity, driving, step)) return;
      activity = now.tool;
      driving = now.driving;
      step = words;
      notifyListeners();
    } on Exception {
      // Only the character needs it.
    } finally {
      _watching = false;
    }
  }

  bool _watching = false;

  /// The last answer, for what its words don't say.
  ChatReply? lastReply;

  /// Returns the answer, or null if there is none.
  /// [openMic]: nobody called 9S for this, the microphone only stayed on after its last answer.
  Future<String?> send(String text, {bool spoken = false, bool openMic = false}) async {
    lastReply = null;
    text = text.trim();
    if (text.isEmpty || thinking) return null;
    final done = asksForYes ? null : onOrder?.call(text);
    if (done != null) {
      _local
        ..add(Message(role: 'user', text: text, created: _now()))
        ..add(Message(role: 'assistant', text: done, created: _now() + 0.001));
      notifyListeners();
      return done;
    }
    final generation = _generation;
    final mine = Message(role: 'user', text: text, created: _now());
    _local.add(mine);
    thinking = true;
    activity = '';
    notifyListeners();
    final watch = Timer.periodic(const Duration(milliseconds: 400), (_) => _watchActivity());
    final aboutScreen = _aboutScreen.hasMatch(text) && !_screenshot.hasMatch(text);
    try {
      if (aboutScreen) await shell.leaveOutOfPictures(true);
      final reply = lastReply = await api.chat(text, spoken: spoken, openMic: openMic);
      if (generation != _generation) return null;
      if (reply.ignored) {
        _local.remove(mine);
        return '';
      }
      onAnswer?.call(text, reply);
      if (reply.saved) {
        // A sync may already be under way from before the answer was ready.
        while (_syncing) {
          await Future<void>.delayed(const Duration(milliseconds: 30));
        }
        await sync();
        _local.remove(mine);
      } else {
        _local.add(Message(role: 'assistant', text: reply.text, created: _now()));
        if (text.startsWith('/reset')) await sync();
      }
      return reply.text;
    } on Exception catch (e) {
      if (generation != _generation) return null;
      final why = e is ApiException ? e.message : "I couldn't reach 9S. Please try again.";
      _local.add(Message(role: 'error', text: why, created: _now()));
      return null;
    } finally {
      watch.cancel();
      if (aboutScreen || driving) unawaited(shell.leaveOutOfPictures(false));
      driving = false;
      step = '';
      thinking = false;
      activity = '';
      notifyListeners();
    }
  }

  static double _now() => DateTime.now().millisecondsSinceEpoch / 1000;

  /// Quit: stop syncing, and stop 9S if this app started it.
  Future<void> shutDown() async {
    _generation++;
    _timer?.cancel();
    api.close();
    brain.stop();
  }

  @override
  void dispose() {
    _generation++;
    _timer?.cancel();
    super.dispose();
  }
}
