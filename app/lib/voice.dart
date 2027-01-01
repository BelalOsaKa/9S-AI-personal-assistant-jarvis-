import 'dart:async';
import 'dart:io';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import 'api.dart';
import 'rich_message.dart';
import 'store.dart';
import 'theme.dart';

/// Something to read aloud, with the voice for its language.
class SpokenPart {
  const SpokenPart(this.text, {required this.arabic});

  final String text;
  final bool arabic;
}

/// The microphone and the voices of the computer. The Windows side is windows/runner/voice.cpp.
class VoicePort {
  static const _channel = MethodChannel('nines/voice');

  void Function(String event, Object? value)? onEvent;

  void connect() => _channel.setMethodCallHandler((call) async => onEvent?.call(call.method, call.arguments));

  bool get available => Platform.isWindows;

  Future<T?> _call<T>(String method, [Object? args]) async {
    try {
      return await _channel.invokeMethod<T>(method, args);
    } on MissingPluginException {
      return null;
    } on PlatformException {
      return null;
    }
  }

  /// [greet]: say "Yes, sir" first. It only beeps otherwise.
  Future<bool> listen({bool greet = false}) async => await _call<bool>('listen', greet) ?? false;

  /// Whether it may say "Yes, sir", also when called by its name.
  Future<void> setGreeting(bool on) => _call('setGreeting', on);

  /// Listen again without a sound, and wait this long for the first word.
  Future<bool> goOn(int seconds) async => await _call<bool>('goOn', seconds) ?? false;

  /// Two falling notes: it doesn't listen any more.
  Future<void> stopped() => _call('stopped');
  Future<void> finish() => _call('finish');
  Future<void> cancel() => _call('cancel');

  /// Nobody said "9S", so be stricter for two minutes.
  Future<void> misheard() => _call('misheard');
  Future<bool> setWakeWord(bool on) async => await _call<bool>('setWakeWord', on) ?? false;
  Future<bool> hasShortcut() async => await _call<bool>('hasShortcut') ?? false;
  Future<void> speak(List<SpokenPart> parts) =>
      _call('speak', [for (final p in parts) {'text': p.text, 'arabic': p.arabic}]);
  Future<void> stopSpeaking() => _call('stopSpeaking');

  /// Sound that arrives in pieces, 24 kHz, 16 bit, mono. The event "spoken" follows after [endSound].
  /// [ownName]: it says "9S", so it must not wake itself.
  Future<bool> beginSound({required bool ownName}) async => await _call<bool>('beginSound', ownName) ?? false;
  Future<void> addSound(Uint8List sound) => _call('addSound', sound);
  Future<void> endSound() => _call('endSound');

  /// "Yes, sir" as 16 kHz sound, or nothing for the voice of Windows.
  Future<void> setGreetingSound(Uint8List sound) => _call('setGreetingSound', sound);
}

enum TalkState { quiet, listening, understanding, answering, speaking }

/// A spoken conversation: listen, turn it into text, ask 9S, read the answer aloud.
class Talk extends ChangeNotifier {
  Talk(this.store, this.port) {
    port
      ..onEvent = _onEvent
      ..connect();
  }

  final NinesStore store;
  final VoicePort port;

  TalkState state = TalkState.quiet;
  double level = 0; // loudness of the microphone, 0 to 1
  String problem = '';
  bool wakeWordOn = false;
  int _turn = 0; // goes up with everything new, so late answers are ignored
  bool _askedBack = false;
  bool misheard = false; // it only sounded like "9S"
  List<SpokenPart> _rest = const []; // what the natural voice couldn't read
  DateTime _voiceBack = DateTime(0); // until then, don't wait for it
  bool _woken = false; // started by hearing "9S", not by a button
  bool _sure = false; // and that was clear
  bool _greeted = false; // and it answered "Yes, sir", so whoever called it is talking to it now
  bool _open = false; // the conversation goes on until the user says that this was all
  bool _following = false; // listening because of that, not because someone called
  int _notForMe = 0; // how often in a row it only heard others, or noise

  static const _patience = 300; // seconds
  static const _mostNotForMe = 5;

  bool get available => port.available;

  /// Turn "9S" on again after a restart.
  Future<void> start() async {
    await updateGreeting();
    if (available && store.settings.wakeWord) await setWakeWord(true, save: false);
  }

  /// Someone who turned its voice off doesn't want "Yes, sir" either.
  Future<void> updateGreeting() async {
    final voice = store.settings.voice;
    var sound = Uint8List(0);
    if (naturalVoices.containsKey(voice)) {
      try {
        sound = (await rootBundle.load('assets/yes_sir_${voice.toLowerCase()}.pcm')).buffer.asUint8List();
      } on Object {
        // Then Windows says it.
      }
    }
    await port.setGreetingSound(sound);
    await port.setGreeting(store.settings.speakAnswers);
  }

  /// Lets the user hear the voice they chose.
  Future<void> tryVoice() async {
    await stop();
    _askedBack = false;
    _voiceBack = DateTime(0);
    _set(TalkState.speaking);
    await _speak(const [
      SpokenPart('Good day, sir. I am 9S, and I am at your service.', arabic: false),
      SpokenPart('أنا 9S يا فندم، وتحت أمر حضرتك في أي وقت.', arabic: true),
    ], _turn);
  }

  static const _cantHear = "Windows couldn't open the microphone or its English speech recogniser.";

  Future<void> setWakeWord(bool on, {bool save = true}) async {
    wakeWordOn = await port.setWakeWord(on);
    problem = on && !wakeWordOn ? _cantHear : '';
    if (save) {
      // Otherwise it goes on trying, because the microphone may not be ready right after Windows starts.
      if (on && !wakeWordOn) await port.setWakeWord(false);
      store.settings
        ..wakeWord = wakeWordOn
        ..save();
    }
    notifyListeners();
  }

  void _set(TalkState value, [String why = '']) {
    state = value;
    problem = why;
    if (value != TalkState.listening) level = 0;
    notifyListeners();
  }

  /// [called]: the user called it, so it answers "Yes, sir". Not when it goes on with a conversation.
  Future<void> listen({bool called = false}) async {
    final turn = ++_turn;
    _woken = misheard = _following = false;
    if (called) _begin();
    if (store.link != Link.online) {
      _open = false;
      return _set(TalkState.quiet, "9S isn't connected yet.");
    }
    final ok = await port.listen(greet: called);
    if (turn != _turn) return;
    if (!ok) _open = false;
    _set(ok ? TalkState.listening : TalkState.quiet,
        ok ? '' : "I can't use the microphone. Check Windows Settings → Privacy & security → Microphone.");
  }

  void _begin() {
    _open = store.settings.keepListening;
    _notForMe = 0;
  }

  /// After an answer: the user may have more to say, without calling it again.
  Future<void> _goOn([String why = '']) async {
    if (!_open) return _set(TalkState.quiet, why);
    final turn = ++_turn;
    _woken = misheard = false;
    _following = true;
    final ok = await port.goOn(_patience);
    if (turn != _turn) return;
    _open = ok;
    _set(ok ? TalkState.listening : TalkState.quiet, why);
  }

  /// Nothing for 9S in that. After a few times it stops listening, because others are talking.
  Future<void> _notMeant([String why = '']) async {
    if (++_notForMe < _mostNotForMe) return _goOn(why);
    _open = false;
    unawaited(port.stopped());
    _set(TalkState.quiet, 'I stopped listening, because others were talking. Call me when you need me.');
  }

  /// The microphone button.
  Future<void> press() async {
    if (store.driving) return store.stopWork(); // it says that it stopped
    switch (state) {
      case TalkState.quiet:
        await listen(called: true);
      case TalkState.listening:
        await port.finish();
      case TalkState.understanding || TalkState.answering || TalkState.speaking:
        await stop();
    }
  }

  Future<void> stop() async {
    _turn++;
    _open = false;
    _set(TalkState.quiet);
    await port.cancel();
    await port.stopSpeaking();
  }

  void _onEvent(String event, Object? value) {
    switch (event) {
      case 'shortcut':
        if (store.driving) {
          unawaited(store.stopWork());
        } else {
          unawaited(state == TalkState.listening ? port.finish() : listen(called: true));
        }
      case 'wake':
        if (store.driving) unawaited(store.stopWork()); // "9S, stop!"
        _turn++;
        _woken = true;
        _sure = value == true;
        _greeted = misheard = _following = false;
        _set(TalkState.listening);
      case 'greeted':
        _greeted = true;
      case 'wakeWord': // the microphone was lost for a while, or is back
        wakeWordOn = value! as bool;
        if (!wakeWordOn) {
          problem = "I can't hear you: the microphone is gone. I keep trying.";
        } else if (state == TalkState.quiet) {
          problem = '';
        }
        notifyListeners();
      case 'level' when state == TalkState.listening:
        level = value! as double;
        notifyListeners();
      case 'nothing' when state == TalkState.listening:
        if (_following || (_woken && _greeted)) unawaited(port.stopped());
        _open = false;
        _set(TalkState.quiet);
      case 'heard' when state == TalkState.listening:
        unawaited(_answer(value! as Uint8List));
      case 'spoken' when state == TalkState.speaking && _rest.isNotEmpty:
        final rest = _rest;
        _rest = const [];
        unawaited(port.speak(rest));
      case 'spoken' when state == TalkState.speaking:
        // In a conversation it goes on listening. Without one only after a question, and not for a yes or no to
        // a critical action: a voice on TV must not be able to approve it.
        if (_open) {
          unawaited(_goOn());
        } else if (_askedBack && !store.asksForYes) {
          unawaited(listen());
        } else {
          _set(TalkState.quiet);
        }
    }
  }

  // Not \W: to Dart every Arabic letter is one, and then "بسرعة" would be "stop" too.
  static final _quiet = RegExp(
      r'^[^\p{L}\p{N}]*(stop( it| talking| listening| please)?|please stop|be quiet|shut up|quiet|hush|اسكت( شوي[ةه]| خلاص)?|بس|وق[ّ]?ف)[^\p{L}\p{N}]*$',
      caseSensitive: false,
      unicode: true);

  Future<void> _answer(Uint8List sound) async {
    final turn = ++_turn;
    _set(TalkState.understanding);
    final String text;
    final bool named, arabic;
    try {
      (:text, :named, :arabic) = await store.api.hear(sound, voice: store.settings.speakAnswers ? store.settings.voice : '');
    } on Exception catch (e) {
      if (turn != _turn) return;
      final problem = e is ApiException ? e.message : "I couldn't reach 9S.";
      _open = false;
      if (!store.settings.speakAnswers) return _set(TalkState.quiet, problem);
      // Said aloud too, because the window may be closed. The voice of Windows needs no internet.
      _askedBack = false;
      _rest = const [];
      _set(TalkState.speaking, problem);
      await port.speak(speakable(problem));
      return;
    }
    if (turn != _turn) return;
    // The name isn't in the text. Often it only sounded like it, and a TV must not give orders. But the text also loses it
    // when the owner did call, so after "Yes, sir" or a clear call the AI decides if this was for 9S.
    final unsure = _woken && !named;
    if (unsure && (text.isEmpty || !(_greeted || _sure) || (!_open && store.asksForYes))) return _falseAlarm();
    if (_woken && !unsure) _begin();
    // Only the name: the question comes now.
    if (_woken && text.isEmpty) return listen();
    final openMic = _following || unsure;
    // "Stop" ends the talk, unless 9S is waiting for a yes or no: then it means no.
    if (text.isEmpty) return openMic ? _notMeant() : _goOn("I beg your pardon, sir, I didn't catch that.");
    if (!store.asksForYes) {
      if (_quiet.hasMatch(text)) {
        unawaited(port.stopped());
        return stop();
      }
      if (saysThatsAll(text)) {
        _open = _askedBack = false;
        store.onAnswer?.call(text, const ChatReply('', saved: false)); // it bows
        if (!store.settings.speakAnswers) return stop();
        _set(TalkState.speaking);
        return _speak([SpokenPart(arabic ? 'تحت أمر حضرتك في أي وقت.' : 'Always a pleasure, sir.', arabic: arabic)], turn);
      }
    }
    await _reply(text, turn, openMic: openMic, unsure: unsure);
  }

  /// It wasn't called. After "Yes, sir" it lets whoever is there hear that it doesn't listen any more.
  Future<void> _falseAlarm() async {
    unawaited(port.misheard());
    if (_open) return _goOn(); // it interrupted 9S in a conversation
    if (_greeted) unawaited(port.stopped());
    misheard = true;
    _set(TalkState.quiet);
  }

  /// Asks something without the microphone, and answers aloud.
  Future<void> ask(String text) async {
    if (state != TalkState.quiet || store.thinking) return;
    await _reply(text, ++_turn);
  }

  Future<void> _reply(String text, int turn, {bool openMic = false, bool unsure = false}) async {
    _set(TalkState.answering);
    while (store.thinking) {
      await Future<void>.delayed(const Duration(milliseconds: 100));
    }
    if (turn != _turn) return;
    final reply = await store.send(text, spoken: true, openMic: openMic);
    if (turn != _turn) return;
    if (store.lastReply?.ignored ?? false) return unsure && !_open ? _falseAlarm() : _notMeant();
    if (unsure && !_open) _begin(); // it was called after all
    _notForMe = 0;
    // Told to hide, or that this was all.
    if (reply == null || (store.settings.avatar && store.settings.avatarHidden) || (store.lastReply?.goodbye ?? false)) _open = false;
    if (reply == null) return _set(TalkState.quiet);
    final parts = speakable(reply);
    if (!store.settings.speakAnswers || parts.isEmpty) return _goOn();
    _askedBack = parts.last.text.endsWith('?') || parts.last.text.endsWith('؟');
    _set(TalkState.speaking);
    await _speak(parts, turn);
  }

  /// With the natural voice if there is one, otherwise with the voice of Windows.
  Future<void> _speak(List<SpokenPart> parts, int turn) async {
    _rest = const [];
    final voice = store.settings.voice;
    final pieces = inPieces(parts);
    if (voice.isEmpty || DateTime.now().isBefore(_voiceBack)) return port.speak(parts);
    // The next piece is made while this one plays.
    Future<Stream<List<int>>?> fetch(int i) async {
      if (i >= pieces.length) return null;
      try {
        return await store.api.voice(pieces[i].text, voice);
      } on Exception {
        return null;
      }
    }

    void drop(Future<Stream<List<int>>?> sound) =>
        unawaited(sound.then((s) => s?.listen((_) {}, onError: (_) {}, cancelOnError: true).cancel()));

    var next = fetch(0);
    // Waking the speaker takes a moment too, so both at once.
    final speaker = port.beginSound(ownName: parts.any((p) => p.text.contains('9S')));
    for (var i = 0; i < pieces.length; i++) {
      final sound = await next;
      if (turn != _turn) return drop(Future.value(sound));
      if (sound == null) {
        _voiceBack = DateTime.now().add(const Duration(minutes: 2));
        if (i == 0) return port.speak(parts);
        _rest = pieces.sublist(i);
        break;
      }
      if (i == 0 && !await speaker) {
        drop(Future.value(sound));
        return port.speak(parts);
      }
      next = fetch(i + 1);
      try {
        final waiting = BytesBuilder(copy: false);
        var enough = i == 0 ? 9600 : 4800; // a little in advance, so the voice doesn't stutter
        await for (final bytes in sound.timeout(const Duration(seconds: 6))) {
          if (turn != _turn) return drop(next);
          waiting.add(bytes);
          if (waiting.length < enough) continue;
          enough = 4800;
          final all = waiting.takeBytes();
          final even = all.length - all.length % 2; // two bytes belong together
          if (even < all.length) waiting.add(all.sublist(even));
          await port.addSound(Uint8List.sublistView(all, 0, even));
        }
        if (turn != _turn) return drop(next);
        await port.addSound(waiting.takeBytes());
      } on Exception {
        // Cut off in the middle: go on with the next piece.
        if (turn != _turn) return drop(next);
      }
    }
    await port.endSound();
  }
}

final _done = RegExp(
    r"^(that s (all|it|enough)|that is (all|it)|that will be all|i m (done|good|fine)|we re done|done|nothing( else| more)?|no thanks|no thank you"
    r'|thanks?( you)?( (so|very) much| a lot)?|never ?mind|(good ?)?bye( bye)?|good ?night|see you( later)?|you can (go|rest|leave)|dismissed|enough|go to sleep'
    r"|i (don t|do not) need (you|anything|any help|help|your help|your assistance)( (else|more))?( any ?more| now)?|for now|now|any ?more|ok(ay)?|all right|alright|great|perfect|no|please|sir|9 ?s|nine s"
    r'|خلاص|خلصت|خلصنا|كفايه|تمام كده|بس كده|بس|كده (تمام|خلاص|كفايه)|شكرا( ليك| جزيلا| اوي)?|متشكر( جدا| اوي)?|تسلم( ايدك)?|الف شكر|سلام|مع السلامه|باي( باي)?|تصبح علي خير|روح( نام| ارتاح| انت)?'
    r'|(انا )?(مش|ما) (محتاج|عايز|عاوز)(ك| حاجه)?( حاجه)?( تاني| دلوقتي)*|مفيش حاجه( تاني)?|ولا حاجه|لا|تمام|ماشي|اوك|اوكي|طيب|دلوقتي|تاني|يا|ناين اس|يا (باشا|معلم|برنس|صاحبي|حبيبي))( |$)');
final _onlyPolite = RegExp(r"^(ok(ay)?|all right|alright|great|perfect|no|now|for now|please|sir|any ?more|9 ?s|nine s|لا|تمام|ماشي|اوك|اوكي|طيب|دلوقتي|تاني|يا|ناين اس|يا (باشا|معلم|برنس|صاحبي|حبيبي))$");

/// "Thanks, that's all": the user needs nothing more. Only if the whole message says that and nothing else.
bool saysThatsAll(String text) {
  var said = text
      .toLowerCase()
      .replaceAll(RegExp('[\u064B-\u0652\u0640]'), '')
      .replaceAll(RegExp('[أإآ]'), 'ا')
      .replaceAll('ة', 'ه')
      .replaceAll('ى', 'ي')
      .replaceAll(RegExp(r'[^\p{L}\p{N}]+', unicode: true), ' ')
      .trim();
  var meant = false;
  while (said.isNotEmpty) {
    final next = _done.firstMatch(said);
    if (next == null) return false;
    meant |= !_onlyPolite.hasMatch(next[0]!.trim());
    said = said.substring(next.end).trim();
  }
  return meant;
}

/// Google's men, and how they sound.
const naturalVoices = {'Charon': 'calm and deep', 'Orus': 'firm', 'Puck': 'lively', 'Iapetus': 'clear'};

/// Whole sentences, short enough that the sound comes quickly.
List<SpokenPart> inPieces(List<SpokenPart> parts, {int longest = 260}) {
  final pieces = <SpokenPart>[];
  for (final part in parts) {
    var piece = '';
    for (final sentence in part.text.split(RegExp(r'(?<=[.!?؟])\s+'))) {
      if (piece.isNotEmpty && piece.length + sentence.length > longest) {
        pieces.add(SpokenPart(piece, arabic: part.arabic));
        piece = '';
      }
      piece = piece.isEmpty ? sentence : '$piece $sentence';
    }
    if (piece.isNotEmpty) pieces.add(SpokenPart(piece, arabic: part.arabic));
  }
  return pieces;
}

final _symbols = RegExp(r'[^\p{L}\p{M}\p{N}\s.,:;!?،؛؟()%$€£+=/@&"“”«»' "'’" r'\-–]', unicode: true);
const _longest = 900; // about a minute

/// What to read aloud from an answer: no code, links or symbols, and not the reminder receipts
/// that repeat what 9S just said.
List<SpokenPart> speakable(String answer) {
  final blocks = [for (final b in parseBlocks(answer)) if (b.kind != BlockKind.code) b];
  final hasText = blocks.any((b) => b.kind != BlockKind.note);
  final parts = <SpokenPart>[];
  var length = 0;
  for (final b in blocks) {
    if (hasText && b.kind == BlockKind.note && !RegExp('^(⚠|⏳|❓|اكتب|Reply)').hasMatch(b.text)) continue;
    final arabic = directionOf(b.text) == TextDirection.rtl;
    final words = [
      for (final p in parseInline(b.text))
        p.link == p.text && p.link != null ? (arabic ? 'اللينك' : 'the link') : p.text
    ].join().replaceAll(RegExp('[\uFE00-\uFE0F]'), '').replaceAll(_symbols, ' ').replaceAll(RegExp(r'\s+'), ' ').trim();
    if (!RegExp(r'[\p{L}\p{N}]', unicode: true).hasMatch(words)) continue;
    void add(String words) {
      final last = parts.isEmpty ? null : parts.last;
      if (last != null && last.arabic == arabic) {
        final pause = RegExp(r'[.!?؟:،,]$').hasMatch(last.text) ? ' ' : '. ';
        parts.last = SpokenPart('${last.text}$pause$words', arabic: arabic);
      } else {
        parts.add(SpokenPart(words, arabic: arabic));
      }
    }

    final room = _longest - length;
    length += words.length;
    if (length > _longest) {
      final start = _beginning(words, room);
      if (start.isNotEmpty) add(start);
      add(arabic ? 'والباقي مكتوب على الشاشة.' : 'The rest is on the screen.');
      break;
    }
    add(words);
  }
  return parts;
}

/// The whole sentences at the start of [text] that fit in [room] letters. Without any, as many words as fit.
String _beginning(String text, int room) {
  if (room < 80) return '';
  final part = text.substring(0, math.min(room, text.length));
  final end = part.lastIndexOf(RegExp(r'[.!?؟](?=\s)'));
  if (end > 40) return part.substring(0, end + 1);
  final space = part.lastIndexOf(' ');
  return space > 0 ? part.substring(0, space) : '';
}
