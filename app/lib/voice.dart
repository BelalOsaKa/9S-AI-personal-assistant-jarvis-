import 'dart:async';
import 'dart:io';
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
      SpokenPart("Yes, sir. I'm 9S.", arabic: false),
      SpokenPart('أنا 9S، تحت أمرك في أي وقت.', arabic: true),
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
    _woken = misheard = false;
    if (store.link != Link.online) return _set(TalkState.quiet, "9S isn't connected yet.");
    final ok = await port.listen(greet: called);
    if (turn != _turn) return;
    _set(ok ? TalkState.listening : TalkState.quiet,
        ok ? '' : "I can't use the microphone. Check Windows Settings → Privacy & security → Microphone.");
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
        misheard = false;
        _set(TalkState.listening);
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
        _set(TalkState.quiet);
      case 'heard' when state == TalkState.listening:
        unawaited(_answer(value! as Uint8List));
      case 'spoken' when state == TalkState.speaking && _rest.isNotEmpty:
        final rest = _rest;
        _rest = const [];
        unawaited(port.speak(rest));
      case 'spoken' when state == TalkState.speaking:
        // 9S asked something, so listen for the answer. Not for a yes or no to a risky action: a
        // voice on TV must not be able to approve it.
        if (_askedBack && !store.asksForYes) {
          unawaited(listen());
        } else {
          _set(TalkState.quiet);
        }
    }
  }

  static final _stop = RegExp(
      r"^\W*(stop|be quiet|never ?mind|that's all|thank you|thanks|خلاص|اسكت|بس|كفاية|شكرا|شكراً)\W*$",
      caseSensitive: false, unicode: true);

  Future<void> _answer(Uint8List sound) async {
    final turn = ++_turn;
    _set(TalkState.understanding);
    final String text;
    final bool named;
    try {
      (:text, :named) = await store.api.hear(sound, voice: store.settings.speakAnswers ? store.settings.voice : '');
    } on Exception catch (e) {
      if (turn != _turn) return;
      final problem = e is ApiException ? e.message : "I couldn't reach 9S.";
      if (!store.settings.speakAnswers) return _set(TalkState.quiet, problem);
      // Said aloud too, because the window may be closed. The voice of Windows needs no internet.
      _askedBack = false;
      _rest = const [];
      _set(TalkState.speaking, problem);
      await port.speak(speakable(problem));
      return;
    }
    if (turn != _turn) return;
    // Nobody said "9S", it only sounded like it. A TV must not give orders.
    if (_woken && !named) {
      misheard = true;
      unawaited(port.misheard());
      return _set(TalkState.quiet);
    }
    // Only the name: the question comes now.
    if (_woken && text.isEmpty) return listen();
    // "Stop" ends the talk, unless 9S is waiting for a yes or no: then it means no.
    if (text.isEmpty) return _set(TalkState.quiet, "I didn't catch that.");
    if (_stop.hasMatch(text) && !store.asksForYes) return _set(TalkState.quiet);
    await _reply(text, turn);
  }

  /// Asks something without the microphone, and answers aloud.
  Future<void> ask(String text) async {
    if (state != TalkState.quiet || store.thinking) return;
    await _reply(text, ++_turn);
  }

  Future<void> _reply(String text, int turn) async {
    _set(TalkState.answering);
    while (store.thinking) {
      await Future<void>.delayed(const Duration(milliseconds: 100));
    }
    if (turn != _turn) return;
    final reply = await store.send(text, spoken: true);
    if (turn != _turn) return;
    if (reply == null) return _set(TalkState.quiet);
    final parts = speakable(reply);
    if (!store.settings.speakAnswers || parts.isEmpty) return _set(TalkState.quiet);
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
    length += words.length;
    if (length > _longest) {
      parts.add(SpokenPart(arabic ? 'والباقي مكتوب على الشاشة.' : 'The rest is on the screen.', arabic: arabic));
      break;
    }
    final last = parts.isEmpty ? null : parts.last;
    if (last != null && last.arabic == arabic) {
      final pause = RegExp(r'[.!?؟:،,]$').hasMatch(last.text) ? ' ' : '. ';
      parts.last = SpokenPart('${last.text}$pause$words', arabic: arabic);
    } else {
      parts.add(SpokenPart(words, arabic: arabic));
    }
  }
  return parts;
}
