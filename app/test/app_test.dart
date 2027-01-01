import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:nines_app/api.dart';
import 'package:nines_app/avatar.dart';
import 'package:nines_app/brain.dart';
import 'package:nines_app/lists.dart';
import 'package:nines_app/main.dart';
import 'package:nines_app/rich_message.dart';
import 'package:nines_app/settings.dart';
import 'package:nines_app/shell.dart';
import 'package:nines_app/store.dart';
import 'package:nines_app/theme.dart';
import 'package:nines_app/voice.dart';

/// A 9S server in memory. Messages can also be added from "another device".
class FakeApi extends NinesApi {
  FakeApi() : super('http://localhost:1', '');

  final List<Message> all = [];
  final List<String> received = [];
  double since = 0;
  String answer = 'hi there';
  List<String> tools = [];
  Exception? down;
  bool garbled = false; // it answers in a form the app doesn't know

  void add(String role, String text, {String channel = 'web'}) => all.add(Message(
      id: all.length + 1, role: role, text: text, channel: channel, created: DateTime.now().millisecondsSinceEpoch / 1000));

  @override
  Future<List<String>> status() async => down != null ? throw down! : ['gemini'];

  @override
  Future<SyncResult> sync(int after) async => garbled
      ? throw TypeError()
      : down != null
          ? throw down!
          : SyncResult(since, [for (final m in all) if (m.id > after && m.created > since) m],
          waiting: waiting, last: all.length);

  List<String> waiting = [];

  String doing = '';
  Duration thinks = Duration.zero;

  bool drives = false;
  bool ignores = false; // it wasn't meant for 9S
  bool ends = false;
  final List<bool> openMics = [];
  String step = '';
  int stops = 0;

  @override
  Future<Activity> activity() async => (tool: doing, driving: drives, step: step);

  @override
  Future<void> stopWork() async => stops++;

  @override
  Future<ChatReply> chat(String text, {bool spoken = false, bool openMic = false}) async {
    received.add(text);
    openMics.add(openMic);
    if (ignores) return const ChatReply('', saved: false, ignored: true);
    if (thinks > Duration.zero) await Future<void>.delayed(thinks);
    if (down != null) throw down!;
    if (text.startsWith('/')) return ChatReply('command: $text', saved: false);
    add('user', text);
    add('assistant', answer);
    waiting = answer.contains('\n▸ ⏳ ') ? ['Delete a.txt'] : []; // as the real 9S does
    return ChatReply(answer, saved: true, tools: tools, goodbye: ends);
  }

  String words = '';
  bool named = true;
  bool? arabic; // null: as the words are
  int voiceWorks = 99; // how many pieces, before it fails
  final List<String> read = [];

  @override
  Future<Stream<List<int>>> voice(String text, String voice) async {
    if (read.length >= voiceWorks) throw const ApiException(502, 'no');
    read.add(text);
    return Stream.fromIterable([Uint8List(9601), Uint8List(3)]);
  }

  @override
  Future<({String text, bool named, bool arabic})> hear(Uint8List sound, {String voice = ''}) async =>
      deaf == null ? (text: words, named: named, arabic: arabic ?? RegExp('[\u0600-\u06ff]').hasMatch(words)) : throw deaf!;
  Exception? deaf; // speech can't be understood

  @override
  Future<List<Reminder>> reminders() async => [Reminder(id: 1, text: 'أذاكر فيزيا', due: DateTime(2030, 1, 1, 20))];

  @override
  Future<List<Fact>> facts() async => [
        const Fact(1, 'Likes tea', topic: 'likes', source: 'interview'),
        const Fact(2, 'Keep answers short', topic: 'rule'),
        const Fact(3, 'An old one'),
      ];
  final List<String> done = [];
  @override
  Future<Doings> doings() async => (
        routines: const [Routine(1, 'Study mode', '(every day at 17:00): volume 20%', timed: true)],
        jobs: const [
          Job(2, 'Compare laptops', status: 'working'),
          Job(1, 'تقرير عن الطاقة', result: 'x', file: r'Documents\9S\x.docx')
        ],
        step: 'Web search',
        alerts: const {'battery': true, 'dates': true},
      );
  @override
  Future<void> runRoutine(int id) async => done.add('run $id');
  @override
  Future<void> switchRoutine(int id, bool on) async => done.add('switch $id $on');
  @override
  Future<void> deleteJob(int id) async => done.add('stop $id');
  @override
  Future<void> switchAlert(String kind, bool on) async => done.add('$kind $on');

  final List<String> studied = [];
  final Map<int, int> updates = {};
  @override
  Future<(List<Topic>, String)> topics() async => (
        [
          Topic(1, 'خلايا البيروفسكايت',
              overview: 'مادة بتحول الضوء لكهرباء.',
              studied: DateTime(2026, 12, 24),
              notes: const ['كفاءتها عالية.'],
              sources: const [(title: 'Perovskite', url: 'https://en.wikipedia.org/wiki/Perovskite')]),
          for (final (i, t) in studied.indexed) Topic(i + 2, t, status: 'studying'),
        ],
        'Reading'
      );
  @override
  Future<void> study(String topic) async => studied.add(topic);
  @override
  Future<void> updateTopic(int id, int every) async => updates[id] = every;

  final Map<int, String> changed = {};
  @override
  Future<void> changeFact(int id, String text) async => changed[id] = text;
  @override
  Future<Training> training() async => Training([(when: DateTime(2026), right: 3, of: 5)], 9);
}

class FakeShell extends Shell {
  final List<String> notes = [];

  @override
  Future<void> notify(String title, String text) async => notes.add(text);
  @override
  Future<void> showWindow() async => notes.add('(window)');
  @override
  Future<void> leaveOutOfPictures(bool on) async => notes.add('(left out: $on)');
}

class FakeBrain extends Brain {
  int starts = 0;

  @override
  Future<void> start(String folder) async => starts++;
}

class FakePort extends VoicePort {
  final List<String> calls = [];
  List<SpokenPart> said = [];
  bool works = true;

  void event(String name, [Object? value]) => onEvent!(name, value);

  @override
  void connect() {}
  @override
  bool get available => true;
  @override
  Future<void> setGreeting(bool on) async => calls.add('greeting $on');
  @override
  Future<bool> listen({bool greet = false}) async {
    calls.add(greet ? 'yes sir' : 'listen');
    return works;
  }

  @override
  Future<bool> goOn(int seconds) async {
    calls.add('go on');
    return works;
  }

  @override
  Future<void> stopped() async => calls.add('stopped');
  @override
  Future<void> finish() async => calls.add('finish');
  @override
  Future<void> cancel() async => calls.add('cancel');
  @override
  Future<void> misheard() async => calls.add('misheard');
  @override
  Future<bool> setWakeWord(bool on) async => on && works;
  @override
  Future<bool> hasShortcut() async => true;
  @override
  Future<void> speak(List<SpokenPart> parts) async {
    calls.add('speak');
    said = parts;
  }

  @override
  Future<void> stopSpeaking() async => calls.add('stopSpeaking');
  int bytes = 0;
  @override
  Future<bool> beginSound({required bool ownName}) async {
    calls.add('sound');
    return works;
  }

  @override
  Future<void> addSound(Uint8List sound) async => bytes += sound.length;
  @override
  Future<void> endSound() async => calls.add('end');
  @override
  Future<void> setGreetingSound(Uint8List sound) async {}
}

class FakeAvatarPort extends AvatarPort {
  final List<String> calls = [];

  @override
  void connect() {}
  @override
  Future<bool> show(String folder, int? x, int? y, double size) async {
    calls.add('show $x $y $size');
    return true;
  }

  @override
  Future<void> hide() async => calls.add('hide');
  @override
  Future<void> mood(String mood) async => calls.add(mood);
  @override
  Future<void> play(String mood) async => calls.add('play $mood');
  @override
  Future<void> step(String text) async => calls.add('step $text');
  bool thinks = true;

  @override
  Future<bool> think(String text) async {
    calls.add('think $text');
    return thinks;
  }

  @override
  Future<void> level(double level) async {}
}

class TestAvatar extends Avatar {
  TestAvatar(super.store, super.talk, super.port);

  @override
  String? get folder => 'pictures';
}

/// With the voice of Windows, so nothing has to be loaded.
AppSettings tempSettings() =>
    AppSettings(File('${Directory.systemTemp.createTempSync('nines').path}/settings.json'))
      ..voice = ''
      ..moving = false; // or a page never comes to rest

void main() {
  group('reading answers', () {
    test('blocks', () {
      final kinds = [
        for (final b in parseBlocks('# Title\ntext\n- one\n2. two\n```py\n# code\n```\n\n▸ ⏰ Reminder set')) b.kind
      ];
      expect(kinds, [
        BlockKind.heading,
        BlockKind.text,
        BlockKind.bullet,
        BlockKind.bullet,
        BlockKind.code,
        BlockKind.note,
      ]);
      expect(parseBlocks('```\nnever closed').single.text, 'never closed');
    });

    test('bold, code and links', () {
      final p = parseInline('see **the [docs](https://a.com/x)** or `code` at https://b.com/y?z=1.');
      expect([for (final x in p) if (x.link != null) x.link], ['https://a.com/x', 'https://b.com/y?z=1']);
      expect(p.firstWhere((x) => x.link == 'https://a.com/x').bold, isTrue);
      expect(p.last.text, '.');
      expect(parseInline('[x](javascript:alert(1))').every((x) => x.link == null), isTrue);
    });

    test('direction follows the first letter', () {
      expect(directionOf('▸ ⏰ اتسجل تذكير #1'), TextDirection.rtl);
      expect(directionOf('123 hello مرحبا'), TextDirection.ltr);
      expect(directionOf('⚠️ Problem'), TextDirection.ltr);
      expect(directionOf('⚠️ مشكلة'), TextDirection.rtl);
    });
  });

  test('the password is never sent over the open internet', () {
    for (final ok in ['http://localhost:8909', 'http://192.168.1.5:8909', 'http://100.101.2.3:8909', 'https://9s.example.com']) {
      expect(addressProblem(ok), isNull, reason: ok);
    }
    for (final bad in ['http://9s.example.com', 'http://8.8.8.8', 'http://100.1.2.3', 'localhost:8909', 'ftp://x.com', '']) {
      expect(addressProblem(bad), isNotNull, reason: bad);
    }
  });

  test('reminder times', () {
    final today = DateTime(2026, 12, 14, 23);
    expect(formatDue(DateTime(2026, 12, 14, 9, 5), '', today), 'Today at 09:05');
    expect(formatDue(DateTime(2026, 12, 15, 20), 'daily', today), 'Tomorrow at 20:00 · every day');
    expect(formatDue(DateTime(2026, 12, 18, 20), '', today), 'Friday at 20:00');
    expect(formatDue(DateTime(2027, 1, 1, 8), 'weekly', today), 'Friday 2027-01-01 at 08:00 · every week');
  });

  test('settings survive a restart and a damaged file', () {
    final file = File('${Directory.systemTemp.createTempSync('nines').path}/a/settings.json');
    AppSettings.load(file)
      ..address = 'https://x.com'
      ..lastSeen = 7
      ..save();
    expect(AppSettings.load(file).address, 'https://x.com');
    expect(AppSettings.load(file).lastSeen, 7);
    expect([for (final f in file.parent.listSync()) f.uri.pathSegments.last], ['settings.json']); // and nothing beside it
    for (final broken in ['{nope', '[]', '{"address": 5}']) {
      file.writeAsStringSync(broken);
      expect(AppSettings.load(file).address, AppSettings.localAddress);
    }
  });

  group('store', () {
    late FakeApi api;
    late FakeShell shell;
    late FakeBrain brain;
    late AppSettings settings;
    late NinesStore store;

    Future<void> begin() async {
      store = NinesStore(settings, shell, brain: brain, connect: (_) => api)..start();
      await Future<void>.delayed(const Duration(milliseconds: 20));
    }

    setUp(() {
      api = FakeApi();
      shell = FakeShell();
      brain = FakeBrain();
      settings = tempSettings();
    });
    tearDown(() => store.dispose());

    test('a message is shown once, and other devices join in', () async {
      await begin();
      expect(store.link, Link.online);
      final sending = store.send('hello');
      expect([for (final m in store.messages) m.text], ['hello']);
      expect(store.thinking, isTrue);
      await sending;
      expect([for (final m in store.messages) m.text], ['hello', 'hi there']);
      api.add('user', 'from my phone', channel: 'telegram');
      await store.sync();
      expect(store.messages.last.text, 'from my phone');
    });

    test('only new reminders notify', () async {
      api.add('assistant', '🔔 old', channel: 'reminder');
      await begin(); // a new device
      expect(shell.notes, isEmpty);
      api.add('assistant', '🔔 new', channel: 'reminder');
      await store.sync();
      await store.sync();
      expect(shell.notes, ['🔔 new']);
      store.dispose();
      api.add('assistant', '🔔 while closed', channel: 'reminder');
      await begin(); // the same device, started again
      expect(shell.notes, ['🔔 new', '🔔 while closed']);
    });

    test('a new chat anywhere clears this one', () async {
      await begin();
      await store.send('hello');
      await Future<void>.delayed(const Duration(milliseconds: 5));
      api.since = DateTime.now().millisecondsSinceEpoch / 1000;
      await store.sync();
      expect(store.messages, isEmpty);
    });

    test('yes or no is asked only for lines written by 9S itself', () async {
      await begin();
      api.answer = 'Shall I?\n• ⏳ Not done yet';
      await store.send('delete it');
      expect(store.asksForYes, isFalse);
      api.answer = 'Ok.\n\n▸ ⏳ Not done yet. I need your OK:\n▸ ❓ Delete';
      await store.send('delete it');
      expect(store.asksForYes, isTrue);
      final question = store.question!.id;
      api.add('assistant', '🔔 Reminder: drink water', channel: 'reminder'); // comes after the question
      await store.sync();
      expect(store.asksForYes, isTrue);
      expect(store.question!.id, question);
      expect(store.waiting, ['Delete a.txt']);
      api.waiting = []; // answered elsewhere, too late, or 9S was restarted
      await store.sync();
      expect(store.asksForYes, isFalse);
      api.answer = '✅ Done';
      await store.send('yes');
      expect(store.asksForYes, isFalse);
    });

    test('an older copy of the memory does not silence notifications', () async {
      for (var i = 0; i < 5; i++) {
        api.add('user', 'x');
      }
      await begin();
      expect(store.settings.lastSeen, 5);
      api.all.removeRange(2, 5);
      await store.sync();
      await store.sync();
      expect((store.messages.length, store.settings.lastSeen), (2, 2));
      final told = <String>[];
      store.onNotification = (text) async {
        told.add(text);
        return true;
      };
      api.add('assistant', '🔔 Reminder: tea', channel: 'reminder');
      await store.sync();
      expect(told, ['🔔 Reminder: tea']);
    });

    test('errors are shown and nothing is lost', () async {
      await begin();
      api.down = const SocketException('gone');
      await store.send('hello');
      expect([for (final m in store.messages) m.role], ['user', 'error']);
      expect(store.thinking, isFalse);
    });

    test('an answer in an unknown form does not end the connection for ever', () async {
      await begin();
      api.garbled = true;
      store.start();
      await Future<void>.delayed(const Duration(milliseconds: 20));
      expect(store.link, Link.offline);
      expect(store.problem, contains('newest version'));
      expect(store.goesOnAsking, isTrue);
    });

    test('a wrong password is not mistaken for being offline', () async {
      api.down = const ApiException(401, 'Wrong or missing password.');
      await begin();
      expect(store.link, Link.locked);
      expect(brain.starts, 0);
    });

    test('9S is started once when it is not running', () async {
      final folder = Directory.systemTemp.createTempSync('brain').path;
      File('$folder/nines/__main__.py').createSync(recursive: true);
      File(Platform.isWindows ? '$folder/.venv/Scripts/pythonw.exe' : '$folder/.venv/bin/python').createSync(recursive: true);
      settings.brainFolder = folder;
      api.down = const SocketException('refused');
      await begin();
      expect(store.link, Link.waking);
      await Future<void>.delayed(const Duration(milliseconds: 3200));
      expect(brain.starts, 1);
      api.down = null;
      await Future<void>.delayed(const Duration(milliseconds: 3200));
      expect(store.link, Link.online);
    });
  });

  group('talking', () {
    late FakeApi api;
    late FakePort port;
    late NinesStore store;
    late Talk talk;
    Future<void> settle() => Future<void>.delayed(const Duration(milliseconds: 20));
    Future<void> say(String words) async {
      api.words = words;
      port.event('heard', Uint8List(4));
      await settle();
    }

    setUp(() async {
      api = FakeApi();
      port = FakePort();
      store = NinesStore(tempSettings(), FakeShell(), brain: FakeBrain(), connect: (_) => api)..start();
      await settle();
      talk = Talk(store, port);
    });
    tearDown(() => store.dispose());

    test('ask, answer aloud, and listen again after a question', () async {
      await talk.start();
      await talk.press();
      expect(port.calls, ['greeting true', 'yes sir']);
      expect(talk.state, TalkState.listening);
      port.event('level', 0.5);
      expect(talk.level, 0.5);
      api.answer = 'Tomorrow at 9. Anything else?';
      await say('when is my exam');
      expect(api.received, ['when is my exam']);
      expect(talk.state, TalkState.speaking);
      expect(port.said.single.text, 'Tomorrow at 9. Anything else?');
      port.event('spoken');
      await settle();
      expect(talk.state, TalkState.listening);
      expect(port.calls.last, 'go on'); // without "Yes, sir" or a beep
      await say('خلاص شكرا يا 9S');
      expect((port.said.single.text, api.received.length), ('تحت أمر حضرتك في أي وقت.', 1)); // no AI needed
      port.event('spoken');
      await settle();
      expect(talk.state, TalkState.quiet);
      expect(port.calls.last, 'speak');
      api.arabic = false; // the owner's rule: always English, whatever they speak
      await talk.press();
      await say('خلاص شكرا');
      expect(port.said.single.text, 'Always a pleasure, sir.');
    });

    test('goes on listening after every order until told that this was all', () async {
      port.event('wake');
      for (final order in ['open spotify', 'volume 40', 'what time is it']) {
        api.answer = 'Done.';
        await say(order);
        port.event('spoken');
        await settle();
        expect(talk.state, TalkState.listening, reason: order);
      }
      expect(api.openMics, [false, true, true]); // only the first one began with its name
      port.event('nothing'); // five minutes of silence
      expect([talk.state, port.calls.last], [TalkState.quiet, 'stopped']);

      port.event('wake');
      api.ends = true; // in words that only the AI understands
      await say('I think I can do the rest myself');
      port.event('spoken');
      await settle();
      expect(talk.state, TalkState.quiet);
    });

    test('after "Yes, sir" the order counts, even if its name got lost in the text', () async {
      api.named = false;
      for (final (sure, greeted) in [(false, true), (true, false)]) {
        api.received.clear();
        port.event('wake', sure);
        if (greeted) port.event('greeted');
        await say('open spotify');
        expect((api.received.lastOrNull, api.openMics.last), ('open spotify', true)); // the AI decides if it was meant
        port.event('spoken');
        await settle();
        expect(talk.state, TalkState.listening); // a conversation like any other
        await talk.stop();
      }
      // It was the TV: falling notes, and no conversation.
      api.ignores = true;
      port.event('wake', false);
      port.event('greeted');
      await say('and now the weather');
      expect([talk.state, talk.misheard], [TalkState.quiet, true]);
      expect(port.calls, containsAllInOrder(['misheard', 'stopped']));
      api.ignores = false;
      // Nobody said anything after "Yes, sir".
      port.calls.clear();
      port.event('wake', true);
      port.event('greeted');
      port.event('nothing');
      expect([talk.state, port.calls.last], [TalkState.quiet, 'stopped']);
    });

    test('only being told to stop ends it, not every order with those letters in it', () async {
      for (final order in [
        'ابعت الملف بسرعة',
        'اشرحلي ببساطة',
        'افتح الكالكوليتر بس',
        'اعمل stop للميوزك',
        'عايز اشتري ملابس',
        'stop the music in five minutes',
      ]) {
        port.event('wake');
        await say(order);
        expect(api.received.lastOrNull, order);
        await talk.stop();
      }
      for (final words in ['بس', 'بس!', 'اسكت.', 'Stop!', 'stop talking', 'be quiet']) {
        port.event('wake');
        final before = api.received.length;
        await say(words);
        expect((talk.state, api.received.length), (TalkState.quiet, before), reason: words);
      }
    });

    test('others talking are ignored, and after a while it stops listening', () async {
      await talk.press();
      await say('hello');
      port.event('spoken');
      await settle();
      api.ignores = true;
      final shown = store.messages.length;
      for (var i = 0; i < 2; i++) {
        await say('buy our new phone today');
        expect(talk.state, TalkState.listening);
      }
      expect((store.messages.length, port.said.length), (shown, 1));
      api.ignores = false;
      await say('open word'); // the count starts again
      port.event('spoken');
      await settle();
      api.ignores = true;
      for (var i = 0; i < 4; i++) {
        await say(i.isEven ? 'the match starts now' : '');
      }
      expect(talk.state, TalkState.listening);
      await say('the news at nine');
      expect([talk.state, port.calls.last], [TalkState.quiet, 'stopped']);
      expect(talk.problem, contains('others were talking'));
    });

    test('without going on, only a question makes it listen again', () async {
      store.settings.keepListening = false;
      api.answer = 'Done.';
      port.event('wake');
      await say('open spotify');
      port.event('spoken');
      await settle();
      expect(talk.state, TalkState.quiet);
    });

    test('knows when that was all', () {
      for (final yes in [
        "Thanks, that's all", 'done', 'ok thank you', "I'm done", "I don't need you anymore", 'good night 9S', 'no thanks', 'خلاص',
        'خلاص شكراً مش محتاج حاجة تاني', 'شكرا يا 9S', 'تمام كده', 'لا شكرا', 'مش عايز حاجة تاني دلوقتي', 'مع السلامة', 'بس كده', 'كفاية كده تمام', 'لا خلاص',
      ]) {
        expect(saysThatsAll(yes), isTrue, reason: yes);
      }
      for (final no in [
        'ok', 'yes', 'no', 'تمام', 'لا', 'thanks, now open Word', 'خلاص افتح الوورد', 'done with the report, delete it', 'never mind the volume, open Word', '', 'سلام إيه يعني',
      ]) {
        expect(saysThatsAll(no), isFalse, reason: no);
      }
    });

    test('outside a conversation it never listens for a yes to a critical action by itself', () async {
      store.settings.keepListening = false;
      api.answer = 'Shall I?\n\n▸ ⏳ Not done yet. I need your OK:\n▸ ❓ Delete it\n▸ Reply “yes” to do it?';
      port.event('wake');
      await say('delete it');
      expect(talk.state, TalkState.speaking);
      port.event('spoken');
      await settle();
      expect(talk.state, TalkState.quiet);
      expect(port.calls, isNot(anyOf(contains('listen'), contains('yes sir'))));
    });

    test('interrupting, silence and late answers', () async {
      port.event('wake');
      await say('tell me a story');
      expect(talk.state, TalkState.speaking);
      port.event('wake'); // "9S" while it speaks
      expect(talk.state, TalkState.listening);
      port.event('spoken'); // of the interrupted answer
      expect(talk.state, TalkState.listening);
      api.named = false; // it was only the TV, so the conversation goes on
      await say('nine yes');
      expect((talk.state, port.calls.last), (TalkState.listening, 'go on'));
      api.named = true;
      port.event('nothing');
      expect(talk.state, TalkState.quiet);
      port.event('wake');
      await say(''); // only "9S": wait for the question
      expect(talk.state, TalkState.listening);
      await say('');
      expect((talk.state, talk.problem), (TalkState.listening, "I beg your pardon, sir, I didn't catch that."));
      expect(api.received.length, 1);
      await talk.stop();

      api.named = false; // the TV said something like "9S"
      port.event('wake');
      await say('buy our new phone today');
      expect(talk.state, TalkState.quiet);
      expect(api.received.length, 1);
      await talk.press(); // with the button, no name is needed
      await say('hello');
      expect(api.received.length, 2);
      await talk.stop();

      port.event('wake');
      api.words = 'cancelled question';
      port.event('heard', Uint8List(4));
      await talk.stop();
      await settle();
      expect(talk.state, TalkState.quiet);
      expect(api.received.length, 2);
    });

    test('no microphone, and the setting is not saved as on', () async {
      port.works = false;
      await talk.press();
      expect(talk.problem, contains('microphone'));
      port.works = true;
      api.named = false; // later something on TV sounds like its name
      port.event('wake');
      port.event('heard', Uint8List(4));
      await settle();
      expect(port.calls, isNot(contains('go on'))); // no conversation has begun, so it doesn't listen by itself
      port.works = false;
      await talk.setWakeWord(true);
      expect(store.settings.wakeWord, isFalse);
    });

    test('what is read aloud', () {
      List<(String, bool)> read(String s) => [for (final p in speakable(s)) (p.text, p.arabic)];
      expect(read("**Sure!** See [the docs](https://a.com) 🎉\n- one\n- two\n```\ncode\n```"),
          [('Sure! See the docs. one. two', false)]);
      expect(read('تمام، هفكرك.\n\n▸ ⏰ اتسجل تذكير #2'), [('تمام، هفكرك.', true)]);
      expect(read('تمام\nOpen https://a.com/x?y=1 now'), [('تمام', true), ('Open the link now', false)]);
      expect(read('Ok.\n\n▸ ⚠️ No reminder was set.').single.$1, 'Ok. No reminder was set.');
      final long = read('${'One two three four five six. ' * 60}The end.').single.$1;
      expect(long, allOf(startsWith('One two'), endsWith('five six. The rest is on the screen.')));
      expect(long.length, inInclusiveRange(800, 960));
      expect(read('كلمة ' * 400).single.$1, allOf(startsWith('كلمة كلمة'), endsWith('كلمة. والباقي مكتوب على الشاشة.')));
      expect(read('${'word ' * 177}end.\nAnd more words here that do not fit any more.').single.$1, endsWith('end. The rest is on the screen.'));
      expect(read('🎉'), isEmpty);
    });
  });

  group('the character', () {
    late FakeApi api;
    late FakePort port;
    late FakeAvatarPort body;
    late FakeShell shell;
    late NinesStore store;
    late Talk talk;
    late Avatar avatar;
    Future<void> settle() => Future<void>.delayed(const Duration(milliseconds: 20));

    setUp(() async {
      api = FakeApi();
      port = FakePort();
      body = FakeAvatarPort();
      shell = FakeShell();
      store = NinesStore(tempSettings(), shell, brain: FakeBrain(), connect: (_) => api)..start();
      await settle();
      talk = Talk(store, port);
      avatar = TestAvatar(store, talk, body);
      await avatar.start();
    });
    tearDown(() {
      avatar.dispose();
      store.dispose();
    });

    test('shows its steps in a window, and a click stops it', () async {
      api
        ..thinks = const Duration(milliseconds: 1400)
        ..doing = 'click'
        ..drives = true
        ..step = 'Click “Save”';
      final job = store.send('click save');
      await Future<void>.delayed(const Duration(milliseconds: 500));
      expect(body.calls, contains('step Click “Save”\n(click here or Esc to stop)'));
      api.step = ''; // the AI thinks about the next one
      await Future<void>.delayed(const Duration(milliseconds: 500));
      expect(store.step, 'Click “Save”');
      body.onEvent!('tap', {});
      body.onEvent!('stop', {});
      port.event('shortcut');
      port.event('wake');
      await settle();
      expect(api.stops, 4);
      expect(port.calls, isNot(contains('yes sir')));
      await job;
      expect(store.driving, isFalse);
      expect(body.calls.last == 'step ' || body.calls.contains('step '), isTrue);
    });

    test('reads with the natural voice, and Windows helps out', () async {
      store.settings.voice = 'Charon';
      const parts = [SpokenPart('One. Two.', arabic: false), SpokenPart('أنا 9S.', arabic: true)];
      await talk.tryVoice();
      expect(api.read.length, 2);
      expect(port.bytes, 2 * 9604);
      expect(port.calls, containsAllInOrder(['sound', 'end']));
      port.event('spoken');
      expect(talk.state, TalkState.quiet);

      api.voiceWorks = 3; // the second piece fails
      await talk.tryVoice();
      port.event('spoken');
      await settle();
      expect(port.said.single.arabic, isTrue);
      expect(talk.state, TalkState.speaking);
      port.event('spoken');
      expect(talk.state, TalkState.quiet);

      port.calls.clear();
      await talk.tryVoice(); // nothing works
      expect(port.calls, contains('speak'));
      expect(port.calls, isNot(contains('end')));

      expect(inPieces(parts).map((p) => p.text), ['One. Two.', 'أنا 9S.']);
      expect(inPieces([SpokenPart('${'a' * 200}. ${'b' * 200}. c.', arabic: false)]).length, 2);
    });

    test('says so when the microphone is gone, and when it is back', () async {
      await talk.setWakeWord(true);
      port.event('wakeWord', false);
      expect((talk.wakeWordOn, talk.problem.contains('microphone is gone')), (false, true));
      expect(store.settings.wakeWord, isTrue); // still wanted
      port.event('wakeWord', true);
      expect((talk.wakeWordOn, talk.problem), (true, ''));
    });

    test('follows a conversation', () async {
      body.onEvent!('tap', {});
      await settle();
      api.words = 'hello';
      port.event('heard', Uint8List(4));
      await settle();
      port.event('spoken');
      await settle();
      expect(body.calls, ['show null null 0.85', 'idle', 'listening', 'understanding', 'working', 'play greeting', 'speaking', 'listening']);
      api.words = 'thanks';
      port.event('heard', Uint8List(4));
      await settle();
      expect(body.calls.sublist(8), ['understanding', 'play thanks', 'speaking']);
    });

    test('shows that something was done, but not while it waits for a yes', () async {
      api.tools = ['open_app'];
      await store.send('open spotify');
      expect(body.calls, contains('play opening'));
      body.calls.clear();
      api
        ..tools = ['delete_file']
        ..answer = 'OK\n\n▸ ⏳ Not done yet. I need your OK:';
      await store.send('delete it');
      await settle();
      expect(body.calls, ['working', 'asking']);
      body.onEvent!('tap', {}); // shows the question, and doesn't listen for the yes
      await settle();
      expect(shell.notes, ['(window)']);
      expect(port.calls, isEmpty);
      api.waiting = []; // after half an hour 9S forgets the question
      await store.sync();
      expect(moodOf(store, talk, DateTime.now()), 'idle');
    });

    test('shows each thing while it happens, and reacts to words', () async {
      api
        ..tools = ['web_search', 'send_email']
        ..doing = 'send_email'
        ..thinks = const Duration(milliseconds: 600);
      await store.send('mail them the news');
      await settle();
      expect(body.calls.skip(1), ['idle', 'working', 'mail', 'play done', 'idle']);
      const chat = ChatReply('ok', saved: true);
      for (final (words, mood) in [
        ('Thank you!', 'thanks'), ('شكرا يا 9S', 'thanks'), ('hello', 'greeting'), ('ازيك', 'greeting'), //
        ('ارقص', 'music'), ('show me your sword', 'fighting'), ('what is 2+2', null), ('this is it', null),
      ]) {
        expect(momentOf(words, chat, 'working'), mood, reason: words);
      }
    });

    test('waves at reminders and sits down when 9S is away', () async {
      store.settings.lastSeen = 1;
      api
        ..add('user', 'x')
        ..add('assistant', '⏰ Study', channel: 'reminder');
      await store.sync();
      await settle();
      expect(body.calls, containsAllInOrder(['think ⏰ Study', 'play reminder']));
      expect(shell.notes, isEmpty); // not twice
      await avatar.hide(true); // nobody to show it, so Windows does
      api.add('assistant', '⏰ **Read** [this](https://a.com)', channel: 'reminder');
      await store.sync();
      await settle();
      expect(shell.notes, ['⏰ **Read** [this](https://a.com)']);
      expect(plainText('⏰ **Read** [this](https://a.com)\n\n▸ now'), '⏰ Read this\nnow');
      await avatar.hide(false);
      store.link = Link.offline;
      expect(moodOf(store, talk, DateTime.now()), 'offline');
    });

    test('remembers its place, and the switch in Settings', () async {
      body.onEvent!('place', {'x': 300, 'y': 900, 'size': 1.2});
      await avatar.setOn(false);
      expect(body.calls.last, 'hide');
      body.calls.clear();
      await avatar.start();
      port.event('wake'); // off is off, even when called
      await settle();
      expect(body.calls, isEmpty);
      await avatar.setOn(true);
      expect(body.calls.first, 'show 300 900 1.2');
    });

    test('asks about the screen from its menu, with its own windows out of the way', () async {
      api
        ..answer = 'A web page.'
        ..tools = ['look_at_screen'];
      body.onEvent!('look', {});
      await settle();
      expect(api.received, ["What's on my screen?"]);
      expect(shell.notes, ['(left out: true)', '(left out: false)']);
      expect(body.calls, contains('play looking'));
      expect(port.said.single.text, 'A web page.');
      shell.notes.clear();
      await store.send('take a screenshot of the screen');
      expect(shell.notes, isEmpty);
    });

    test('says aloud why it did not understand', () async {
      api.deaf = const ApiException(502, "I can't reach the internet.");
      port.event('wake');
      port.event('heard', Uint8List(4));
      await settle();
      expect([talk.state, talk.problem], [TalkState.speaking, "I can't reach the internet."]);
      expect(port.said.single.text, "I can't reach the internet.");
      port.event('spoken');
      expect(talk.state, TalkState.quiet); // and it doesn't listen again by itself
      expect(api.received, isEmpty);
    });

    test('hides when told to, and comes back when called', () async {
      Future<void> hear(String words, {bool named = true}) async {
        api
          ..words = words
          ..named = named;
        port.event('wake');
        port.event('heard', Uint8List(4));
        await settle();
      }

      expect(await store.send('9S, hide!'), 'Very good, sir. Call me should you need me.');
      expect(api.received, isEmpty); // no AI needed
      expect([avatar.visible, store.settings.avatarHidden], [false, true]);
      await avatar.start(); // still hidden after a restart
      expect(avatar.visible, isFalse);

      port.event('wake');
      await settle();
      expect(avatar.visible, isTrue);
      expect(body.calls.last, 'listening');
      port.event('nothing'); // only its name was said, so it stays
      await settle();
      expect(avatar.visible, isTrue);

      await hear('اختفي');
      expect([avatar.visible, port.said.single.text], [false, 'تحت أمرك يا فندم. ناديني وقت ما تحتاجني.']);
      port.event('spoken');
      await hear('some film', named: false); // nobody called it
      expect([avatar.visible, store.settings.avatarHidden], [false, true]);
      await hear('what time is it');
      expect(avatar.visible, isTrue);

      body.onEvent!('hide', {}); // from its menu
      await settle();
      expect(avatar.visible, isFalse);
      expect(await store.send('ارجع'), 'أنا في خدمة حضرتك.');
      await settle();
      expect(avatar.visible, isTrue);
    });

    test('knows an order to hide from a question about hiding', () {
      for (final yes in ['hide', 'Hide yourself please', 'استخبى يا 9S', '9S اختفي دلوقتي']) {
        expect(wantsHidden(yes), isTrue, reason: yes);
      }
      for (final no in ['come back', 'اظهر', '9S', 'انت فين؟']) {
        expect(wantsHidden(no), isFalse, reason: no);
      }
      for (final other in ['how do I hide a file', 'hide the taskbar', 'when does the bus come back', 'ارجع للموضوع']) {
        expect(wantsHidden(other), isNull, reason: other);
      }
    });
  });

  testWidgets('every page opens, wide and narrow', (tester) async {
    final api = FakeApi()
      ..waiting = ['مسح a.txt']
      ..add('user', 'ازيك')
      ..add('assistant', 'أهلاً **بيك**\n\n▸ ⏳ لسه ما اتنفذش، محتاج موافقتك:\n▸ ❓ مسح\n▸ اكتب «نعم» عشان أنفذ، أو «لا» عشان ألغي.');
    final store = NinesStore(tempSettings(), FakeShell(), brain: FakeBrain(), connect: (_) => api)..start();
    for (final size in const [Size(1080, 760), Size(420, 560)]) {
      tester.view
        ..physicalSize = size
        ..devicePixelRatio = 1;
      final talk = Talk(store, FakePort());
      await tester.pumpWidget(NinesApp(store, talk, TestAvatar(store, talk, FakeAvatarPort())));
      await tester.pump(const Duration(milliseconds: 100));
      expect(find.text('نعم، نفّذ'), findsOneWidget);
      for (final (page, expected) in [('Reminders', 'أذاكر فيزيا'), ('Memory', 'Likes tea'), ('Settings', '9S address')]) {
        await tester.tap(find.text(page).first);
        await tester.pumpAndSettle();
        expect(find.text(expected), findsOneWidget, reason: '$page at $size');
      }
      await tester.tap(find.text('Chat').first);
      await tester.pumpAndSettle();
    }
    await tester.tap(find.text('نعم، نفّذ'));
    await tester.pump(const Duration(milliseconds: 100));
    expect(api.received, ['نعم']);

    await tester.tap(find.text('Memory').first);
    await tester.pumpAndSettle();
    expect(find.text('How 9S should behave'), findsOneWidget); // the topics, rules first
    expect(find.textContaining('3 of 5'), findsOneWidget);
    await tester.ensureVisible(find.byTooltip('Correct').first);
    await tester.pumpAndSettle();
    await tester.tap(find.byTooltip('Correct').first);
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField).last, 'Be brief');
    await tester.tap(find.text('Save'));
    await tester.pumpAndSettle();
    expect(api.changed, {2: 'Be brief'});
    await tester.ensureVisible(find.text('Interview me'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Interview me'));
    await tester.pumpAndSettle();
    expect(api.received.last, '/interview');

    await tester.tap(find.text('Knowledge').first);
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField).last, 'solar cells');
    await tester.tap(find.text('Study'));
    await tester.pumpAndSettle();
    expect(api.studied, ['solar cells']);
    expect(find.text('Reading…'), findsOneWidget);
    await tester.tap(find.text('خلايا البيروفسكايت'));
    await tester.pumpAndSettle();
    expect(find.text('مادة بتحول الضوء لكهرباء.'), findsOneWidget);
    expect(find.textContaining('en.wikipedia.org'), findsOneWidget);
    await tester.ensureVisible(find.text("Don't update"));
    await tester.pumpAndSettle();
    await tester.tap(find.text("Don't update"));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Update every week').last);
    await tester.pumpAndSettle();
    expect(api.updates, {1: 7});

    tester.view.physicalSize = const Size(420, 1600); // all of it is built
    await tester.tap(find.text('Routines').first);
    await tester.pumpAndSettle();
    expect(find.text('Web search…'), findsOneWidget);
    expect(find.text('Calendar events'), findsNothing); // not connected
    await tester.tap(find.byTooltip('Start now'));
    await tester.tap(find.byType(Switch).first);
    await tester.pumpAndSettle();
    await tester.ensureVisible(find.byTooltip('Stop'));
    await tester.pumpAndSettle();
    await tester.tap(find.byTooltip('Stop'));
    await tester.pumpAndSettle();
    await tester.ensureVisible(find.text('Battery is low'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Battery is low'));
    await tester.pumpAndSettle();
    expect(api.done, ['run 1', 'switch 1 false', 'stop 2', 'battery false']);
    tester.view.reset();
    store.dispose();
  });
}
