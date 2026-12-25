import 'dart:async';
import 'dart:io';

import 'package:flutter/services.dart';

import 'api.dart';
import 'brain.dart';
import 'store.dart';
import 'voice.dart';

/// The window with the character. The Windows side is windows/runner/avatar.cpp.
class AvatarPort {
  static const _channel = MethodChannel('nines/avatar');

  void Function(String event, Map<Object?, Object?> place)? onEvent;

  void connect() => _channel.setMethodCallHandler(
      (call) async => onEvent?.call(call.method, call.arguments as Map<Object?, Object?>? ?? const {}));

  Future<T?> _call<T>(String method, [Object? args]) async {
    try {
      return await _channel.invokeMethod<T>(method, args);
    } on MissingPluginException {
      return null;
    } on PlatformException {
      return null;
    }
  }

  /// False if its pictures aren't there.
  Future<bool> show(String folder, int? x, int? y, double size) async =>
      await _call<bool>('show', {'folder': folder, 'x': x, 'y': y, 'size': size}) ?? false;
  Future<void> hide() => _call('hide');
  Future<void> mood(String mood) => _call('mood', mood);
  Future<void> play(String mood) => _call('play', mood);
  /// Shows a notification in a cloud above it. False if it isn't on the screen.
  Future<bool> think(String text) async => await _call<bool>('think', text) ?? false;
  /// What it does in another window, in the cloud until ''.
  Future<void> step(String text) => _call('step', text);
  Future<void> level(double level) => _call('level', level);
}

/// A message without its marks for bold text, links and lists, which the cloud can't show.
String plainText(String text) => text
    .replaceAllMapped(RegExp(r'\[([^\]\n]+)\]\([^)\n]*\)'), (m) => m[1]!)
    .replaceAll(RegExp(r'\*\*|`'), '')
    .replaceAll(RegExp(r'^(▸|#+) ', multiLine: true), '')
    .replaceAll(RegExp(r'\n{2,}'), '\n')
    .trim();

/// The animation for each thing 9S can do.
const _moodOfTool = {
  'web_search': 'searching',
  'read_webpage': 'searching',
  'study_topic': 'reading',
  'run_routine': 'opening',
  'save_routine': 'memory',
  'list_routines': 'reminder',
  'delete_routine': 'deleting',
  'start_job': 'searching',
  'stop_jobs': 'deleting',
  'write_document': 'files',
  'search_knowledge': 'reading',
  'find_files': 'files',
  'list_folder': 'files',
  'read_file': 'reading',
  'create_folder': 'files',
  'move_file': 'files',
  'open_file': 'opening',
  'open_app': 'opening',
  'open_website': 'opening',
  'delete_file': 'deleting',
  'forget': 'deleting',
  'search_documents': 'reading',
  'read_document': 'reading',
  'list_documents': 'reading',
  'check_email': 'mail',
  'read_email': 'mail',
  'send_email': 'mail',
  'calendar_events': 'calendar',
  'add_calendar_event': 'calendar',
  'change_calendar_event': 'calendar',
  'delete_calendar_event': 'calendar',
  'set_reminder': 'reminder',
  'list_reminders': 'reminder',
  'cancel_reminder': 'reminder',
  'remember': 'memory',
  'update_fact': 'memory',
  'search_memory': 'memory',
  'set_volume': 'volume',
  'control_media': 'music',
  'take_screenshot': 'camera',
  'look_at_screen': 'looking',
  'computer_power': 'power',
  'read_screen': 'looking',
  'use_window': 'opening',
};

/// Tools that change something, so there is something to be proud of.
const _changes = {
  'open_app', 'open_website', 'open_file', 'set_volume', 'control_media', 'take_screenshot', 'create_folder', //
  'move_file', 'delete_file', 'set_reminder', 'cancel_reminder', 'add_calendar_event', 'change_calendar_event', 'delete_calendar_event', 'send_email', 'remember', 'update_fact', 'forget',
  'run_routine', 'save_routine', 'write_document',
};

/// Things said to 9S that it reacts to with more than words. Short messages only, so that
/// "translate hello" in a long question doesn't count.
final _reactions = {
  'thanks': RegExp(r'\b(thanks|thank you|thx|well done|good job)\b|شكرا|شكراً|تسلم|برافو|عاش'),
  'music': RegExp(r'\bdance\b|ارقص|رقص'),
  'fighting': RegExp(r'\b(fight|attack|sword)\b|سيف|قاتل|اضرب'),
  'greeting': RegExp(r'^(hi|hello|hey|good (morning|evening)|bye|good night)\b|^(اهلا|أهلا|ازيك|إزيك|السلام عليكم|صباح|مساء|سلام|باي)'),
};

const _name = r'(9 ?s|nine ?s|ناين إس|ناين اس)';
final _hide = RegExp(
    '^($_name )?(please )?(hide|hide yourself|go hide|disappear|go away|اختفي|اختفى|استخبى|استخبي|اخفي نفسك|خبي نفسك)'
    '( now| please| دلوقتي| شوية| لو سمحت)?( يا)?( $_name)?\$');
final _show = RegExp(
    '^($_name )?(please )?(show yourself|come back|come here|appear|where are you|اظهر|اظهري|ارجع|تعالى|تعال|انت فين|إنت فين)'
    '( now| please| دلوقتي| تاني| لو سمحت)?( يا)?( $_name)?\$|^(يا )?$_name\$');

/// True for "hide", false for "come back", null for anything else.
bool? wantsHidden(String text) {
  final words = text.toLowerCase().replaceAll(RegExp(r'[^\p{L}\p{N}\s]', unicode: true), ' ').replaceAll(RegExp(r'\s+'), ' ').trim();
  return _hide.hasMatch(words) ? true : _show.hasMatch(words) ? false : null;
}

/// The animation for an answer that just came, or null. [shown] is what was on the screen until now.
String? momentOf(String question, ChatReply reply, String shown) {
  if (reply.text.contains('\n▸ ⏳ ')) return null; // it only waits for a yes
  final tools = [for (final t in reply.tools) if (_moodOfTool.containsKey(t)) t];
  if (tools.isNotEmpty) {
    final tool = tools.lastWhere(_changes.contains, orElse: () => tools.last);
    final mood = _moodOfTool[tool]!;
    if (mood != shown) return mood; // it was too quick to see
    return _changes.contains(tool) ? 'done' : null;
  }
  final words = question.trim().toLowerCase();
  if (words.length > 40) return null;
  for (final MapEntry(:key, :value) in _reactions.entries) {
    if (value.hasMatch(words)) return key;
  }
  return null;
}

/// What the character should be doing right now.
String moodOf(NinesStore store, Talk talk, DateTime now) {
  switch (talk.state) {
    case TalkState.listening:
      return 'listening';
    case TalkState.understanding:
      return 'understanding';
    case TalkState.speaking:
      return 'speaking';
    case TalkState.answering:
      return _moodOfTool[store.activity] ?? 'working';
    case TalkState.quiet:
  }
  if (store.thinking) return _moodOfTool[store.activity] ?? 'working';
  if (store.link != Link.online) return 'offline';
  // 9S forgets a question after half an hour, so the character stops asking then too.
  if (store.asksForYes && now.millisecondsSinceEpoch / 1000 - store.messages.last.created < 30 * 60) return 'asking';
  return 'idle';
}

/// Keeps the character in step with what 9S does.
class Avatar {
  Avatar(this.store, this.talk, this.port) {
    port
      ..onEvent = _onEvent
      ..connect();
    store.addListener(_update);
    talk.addListener(_update);
    store
      ..onNotification = _think
      ..onOrder = _order
      ..onAnswer = (question, reply) {
        final moment = momentOf(question, reply, _mood);
        if (visible && moment != null) unawaited(port.play(moment));
      };
  }

  final NinesStore store;
  final Talk talk;
  final AvatarPort port;

  bool visible = false;
  bool _called = false; // shown because it seems to be called
  String _mood = '';
  String _step = '';
  Timer? _timer;

  /// Where the pictures are, or null if this computer has none.
  String? get folder {
    if (!Platform.isWindows) return null;
    final brain = Brain.find(store.settings.brainFolder);
    final path = brain == null ? null : '$brain\\data\\avatar';
    return path != null && File('$path\\idle_0.png').existsSync() ? path : null;
  }

  Future<void> start() async {
    if (store.settings.avatar && !store.settings.avatarHidden) await _show(true);
  }

  /// The switch in Settings.
  Future<void> setOn(bool on) {
    store.settings.avatar = on;
    return hide(false);
  }

  /// Out of sight until it is called, or back.
  Future<void> hide(bool hidden) async {
    final s = store.settings
      ..avatarHidden = hidden
      ..save();
    await _show(s.avatar && !hidden);
  }

  Future<bool> _think(String text) async {
    if (!visible || !await port.think(plainText(text))) return false;
    unawaited(port.play('reminder'));
    return true;
  }

  String? _order(String text) {
    final hidden = wantsHidden(text);
    if (hidden == null || !store.settings.avatar || folder == null) return null;
    _called = false;
    unawaited(hide(hidden));
    final arabic = RegExp(r'[\u0600-\u06FF]').hasMatch(text);
    if (hidden) return arabic ? 'حاضر، ناديني لما تحتاجني.' : 'OK. Call me when you need me.';
    return arabic ? 'أنا هنا.' : "I'm here.";
  }

  int _turn = 0;

  Future<void> _show(bool on) async {
    final turn = ++_turn; // so a late answer to an earlier order changes nothing
    final s = store.settings;
    _timer?.cancel();
    if (!on) {
      visible = false;
      return port.hide();
    }
    final path = folder;
    final shown = visible || (path != null && await port.show(path, s.avatarX, s.avatarY, s.avatarSize));
    if (turn != _turn) return;
    if (!visible) _mood = '';
    visible = shown;
    _timer = Timer.periodic(const Duration(seconds: 30), (_) => _update());
    _update();
  }

  void _update() {
    // Called by its name, the shortcut or the microphone button: it comes back.
    final s = store.settings;
    if (s.avatar && s.avatarHidden && talk.state == TalkState.listening) {
      _called = true;
      unawaited(hide(false));
    } else if (_called && talk.state == TalkState.quiet) {
      _called = false;
      if (talk.misheard) unawaited(hide(true)); // nobody called it
    }
    if (!visible) return;
    final step = !store.driving ? '' : store.step.isEmpty ? '…' : store.step;
    if (step != _step) {
      _step = step;
      final arabic = RegExp(r'[\u0600-\u06FF]').hasMatch(step);
      unawaited(port.step(step.isEmpty ? '' : '$step\n${arabic ? '(دوس هنا أو Esc للإيقاف)' : '(click here or Esc to stop)'}'));
    }
    if (talk.state == TalkState.listening) unawaited(port.level(talk.level));
    final mood = moodOf(store, talk, DateTime.now());
    if (mood == _mood) return;
    _mood = mood;
    unawaited(port.mood(mood));
  }

  void _onEvent(String event, Map<Object?, Object?> place) {
    switch (event) {
      case 'tap':
        // It asks something that needs a yes or no: show the question instead of listening.
        unawaited(_mood == 'asking' && !store.driving ? store.shell.showWindow() : talk.press());
      case 'look':
        unawaited(talk.ask("What's on my screen?"));
      case 'stop':
        unawaited(store.stopWork());
      case 'open':
        unawaited(store.shell.showWindow());
      case 'hide':
        unawaited(hide(true));
      case 'place':
        store.settings
          ..avatarX = place['x'] as int?
          ..avatarY = place['y'] as int?
          ..avatarSize = (place['size'] as num?)?.toDouble() ?? store.settings.avatarSize
          ..save();
    }
  }

  void dispose() {
    _timer?.cancel();
    store.removeListener(_update);
    talk.removeListener(_update);
  }
}
