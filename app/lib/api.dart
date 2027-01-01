import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

/// One message in the shared chat.
class Message {
  const Message({this.id = 0, required this.role, required this.text, this.channel = '', required this.created});

  factory Message.fromJson(Map<String, dynamic> j) => Message(
        id: j['id'] as int,
        role: j['role'] as String,
        text: j['content'] as String,
        channel: j['channel'] as String? ?? '',
        created: (j['created'] as num).toDouble(),
      );

  final int id; // 0: only on this device
  final String role; // user, assistant or error
  final String text;
  final String channel;
  final double created; // seconds since 1970

  bool get fromUser => role == 'user';
  bool get isReminder => channel == 'reminder';
}

class Reminder {
  const Reminder({required this.id, required this.text, required this.due, this.repeat = ''});

  factory Reminder.fromJson(Map<String, dynamic> j) => Reminder(
        id: j['id'] as int,
        text: j['text'] as String,
        due: DateTime.fromMillisecondsSinceEpoch(((j['due'] as num) * 1000).round()),
        repeat: j['repeat'] as String? ?? '',
      );

  final int id;
  final String text;
  final DateTime due;
  final String repeat;
}

class Fact {
  const Fact(this.id, this.text, {this.topic = '', this.source = ''});

  final int id;
  final String text;
  final String topic; // about, studies, ... or '' for older ones
  final String source; // told, interview, correction, test, chat or habit
}

/// How far 9S is with getting to know its owner.
class Training {
  const Training(this.scores, this.questionsLeft);

  final List<({DateTime when, int right, int of})> scores;
  final int questionsLeft;
}

/// Something 9S studied on the internet.
class Topic {
  const Topic(this.id, this.name,
      {this.status = 'ready', this.problem = '', this.overview = '', this.every = 0, this.studied, this.notes = const [], this.sources = const []});

  final int id;
  final String name;
  final String status; // waiting, studying, ready or failed
  final String problem;
  final String overview;
  final int every; // days between updates, 0 for never
  final DateTime? studied;
  final List<String> notes;
  final List<({String title, String url})> sources;
}

class Routine {
  const Routine(this.id, this.name, this.about, {this.enabled = true, this.timed = false});

  final int id;
  final String name;
  final String about;
  final bool enabled;
  final bool timed; // starts by itself
}

/// Longer work in the background.
class Job {
  const Job(this.id, this.goal, {this.status = 'done', this.result = '', this.file = ''});

  final int id;
  final String goal;
  final String status; // waiting, working, done, failed or stopped
  final String result;
  final String file;

  bool get active => status == 'waiting' || status == 'working';
}

typedef Doings = ({List<Routine> routines, List<Job> jobs, String step, Map<String, bool> alerts});

class SyncResult {
  const SyncResult(this.since, this.messages, {this.waiting, this.last});

  final double since; // when the current chat began
  final List<Message> messages;
  final List<String>? waiting; // what 9S does after a yes, in words
  final int? last; // the newest message 9S has, in any chat
}

class ChatReply {
  const ChatReply(this.text, {required this.saved, this.tools = const [], this.ignored = false, this.goodbye = false});

  final String text;
  final bool saved; // it will arrive with the next sync
  final List<String> tools; // what 9S used for it
  final bool ignored; // it wasn't meant for 9S: a TV, or someone else in the room
  final bool goodbye; // the user needs nothing more
}

/// 9S answered, but said no. [status] is the HTTP code.
class ApiException implements Exception {
  const ApiException(this.status, this.message);

  final int status;
  final String message;

  bool get wrongPassword => status == 401 || status == 403;

  @override
  String toString() => message;
}

/// True for this computer, home networks and private VPN addresses (such as Tailscale).
bool isPrivateHost(String host) {
  if (host == 'localhost' || host.endsWith('.local') || host.endsWith('.ts.net')) return true;
  final ip = InternetAddress.tryParse(host);
  if (ip == null) return false;
  if (ip.isLoopback) return true;
  if (ip.type != InternetAddressType.IPv4) return ip.isLinkLocal;
  final b = ip.rawAddress;
  return b[0] == 10 ||
      (b[0] == 172 && b[1] >= 16 && b[1] < 32) ||
      (b[0] == 192 && b[1] == 168) ||
      (b[0] == 100 && b[1] >= 64 && b[1] < 128);
}

bool isThisComputer(Uri address) =>
    address.host == 'localhost' || (InternetAddress.tryParse(address.host)?.isLoopback ?? false);

/// Returns what is wrong with a server address, or null if it can be used.
String? addressProblem(String text) {
  final uri = Uri.tryParse(text.trim());
  if (uri == null || uri.host.isEmpty || !(uri.isScheme('http') || uri.isScheme('https'))) {
    return 'Write it like http://localhost:8909 or https://9s.example.com';
  }
  if (uri.isScheme('http') && !isPrivateHost(uri.host)) {
    return 'Use https for a server on the internet, or others could read your chats and password.';
  }
  return null;
}

/// Talks to the 9S server.
/// What 9S is doing now. [driving]: it clicks and types in other windows, and [step] says what.
typedef Activity = ({String tool, bool driving, String step});

class NinesApi {
  NinesApi(String address, this.password) : base = Uri.parse(address.trim());

  final Uri base;
  final String password;
  final HttpClient _http = HttpClient()..connectionTimeout = const Duration(seconds: 8);

  Future<dynamic> _send(String method, String path,
      {Map<String, String>? query, Object? body, Uint8List? sound, Duration timeout = const Duration(seconds: 20)}) async {
    final uri = base.replace(path: path, queryParameters: query);
    Future<dynamic> run() async {
      final request = await _http.openUrl(method, uri);
      request.followRedirects = false; // a redirect could carry the password somewhere else
      if (password.isNotEmpty) request.headers.set('Authorization', 'Bearer $password');
      if (body != null) {
        request.headers.contentType = ContentType('application', 'json', charset: 'utf-8');
        request.add(utf8.encode(jsonEncode(body)));
      }
      if (sound != null) {
        request.headers.contentType = ContentType('audio', 'wav');
        request.add(sound);
      }
      final response = await request.close();
      final text = await response.transform(utf8.decoder).join();
      dynamic data;
      try {
        data = jsonDecode(text);
      } on FormatException {
        data = null;
      }
      if (response.statusCode != 200) {
        final detail = data is Map ? data['detail'] : null;
        throw ApiException(response.statusCode, detail is String ? detail : 'Error ${response.statusCode}');
      }
      if (data == null) throw const ApiException(200, 'That address is not a 9S server.');
      return data;
    }

    return run().timeout(timeout);
  }

  /// Names of the AI providers 9S can use.
  Future<List<String>> status() async {
    final data = await _send('GET', '/api/status', timeout: const Duration(seconds: 8));
    if (data is! Map || data['name'] != '9S') {
      throw const ApiException(200, 'That address is not a 9S server.');
    }
    return (data['providers'] as List).cast<String>();
  }

  Future<SyncResult> sync(int after) async {
    final data = await _send('GET', '/api/sync', query: {'after': '$after'}) as Map<String, dynamic>;
    return SyncResult((data['since'] as num).toDouble(),
        [for (final m in data['messages'] as List) Message.fromJson(m as Map<String, dynamic>)],
        waiting: (data['waiting'] as List?)?.cast<String>(), last: data['last'] as int?);
  }

  /// Can take minutes when the free AI models are busy.
  /// The tool 9S is using at this moment, or nothing.
  Future<Activity> activity() async {
    final data = await _send('GET', '/api/activity', timeout: const Duration(seconds: 3)) as Map;
    return (tool: data['tool'] as String? ?? '', driving: data['driving'] as bool? ?? false, step: data['step'] as String? ?? '');
  }

  /// Stops what 9S does in other windows.
  Future<void> stopWork() => _send('POST', '/api/stop', body: const {}, timeout: const Duration(seconds: 3));

  Future<ChatReply> chat(String text, {bool spoken = false, bool openMic = false}) async {
    final data = await _send('POST', '/api/chat', body: {'message': text, 'spoken': spoken, 'open_mic': openMic}, timeout: const Duration(minutes: 6));
    return ChatReply(data['reply'] as String,
        saved: data['saved'] as bool? ?? false, tools: (data['tools'] as List? ?? const []).cast<String>(),
        ignored: data['ignored'] as bool? ?? false, goodbye: data['goodbye'] as bool? ?? false);
  }

  /// The words in a WAV recording, empty if nobody spoke, and whether 9S was called by name.
  /// [voice] is the natural voice that will read the answer, if any.
  /// What was said, if 9S was called by name in it, and if it answers this in Arabic.
  Future<({String text, bool named, bool arabic})> hear(Uint8List sound, {String voice = ''}) async {
    final data = await _send('POST', '/api/speech', query: {'voice': voice}, sound: sound, timeout: const Duration(seconds: 50));
    return (text: data['text'] as String, named: data['named'] as bool, arabic: data['arabic'] == true);
  }

  /// [text] read by a natural voice, while it is being made: 24 kHz, 16 bit, mono.
  Future<Stream<List<int>>> voice(String text, String voice) {
    Future<Stream<List<int>>> run() async {
      final request = await _http.openUrl('POST', base.replace(path: '/api/voice'));
      request.followRedirects = false;
      if (password.isNotEmpty) request.headers.set('Authorization', 'Bearer $password');
      request.headers.contentType = ContentType('application', 'json', charset: 'utf-8');
      request.add(utf8.encode(jsonEncode({'text': text, 'voice': voice})));
      final response = await request.close();
      if (response.statusCode == 200) return response;
      unawaited(response.drain<void>().catchError((_) {}));
      throw ApiException(response.statusCode, 'No natural voice right now.');
    }

    return run().timeout(const Duration(seconds: 7));
  }

  Future<List<Reminder>> reminders() async => [
        for (final r in await _send('GET', '/api/reminders/active') as List)
          Reminder.fromJson(r as Map<String, dynamic>)
      ];

  Future<void> cancelReminder(int id) => _send('DELETE', '/api/reminders/$id');

  Future<List<Fact>> facts() async =>
      [
        for (final f in await _send('GET', '/api/facts') as List)
          Fact(f['id'] as int, f['text'] as String,
              topic: f['topic'] as String? ?? '', source: f['source'] as String? ?? '')
      ];

  Future<void> changeFact(int id, String text) => _send('PUT', '/api/facts/$id', body: {'text': text});

  Future<Training> training() async {
    final data = await _send('GET', '/api/training') as Map;
    return Training([
      for (final s in data['scores'] as List)
        (
          when: DateTime.fromMillisecondsSinceEpoch(((s['when'] as num) * 1000).round()),
          right: s['right'] as int,
          of: s['of'] as int,
        )
    ], data['questions_left'] as int);
  }

  /// The topics, and what is being done now, such as "Reading".
  Future<(List<Topic>, String)> topics() async {
    final data = await _send('GET', '/api/topics') as Map;
    return (
      [
        for (final t in data['topics'] as List)
          Topic(
            t['id'] as int,
            t['name'] as String,
            status: t['status'] as String,
            problem: t['problem'] as String,
            overview: t['overview'] as String,
            every: t['every'] as int,
            studied: (t['studied'] as num) == 0
                ? null
                : DateTime.fromMillisecondsSinceEpoch(((t['studied'] as num) * 1000).round()),
            notes: [for (final n in t['notes'] as List) n as String],
            sources: [for (final s in t['sources'] as List) (title: s['title'] as String, url: s['url'] as String)],
          )
      ],
      data['now'] as String
    );
  }

  Future<void> study(String topic) => _send('POST', '/api/topics', body: {'topic': topic});
  Future<void> studyAgain(int id) => _send('POST', '/api/topics/$id/again');
  Future<void> updateTopic(int id, int every) => _send('PUT', '/api/topics/$id', body: {'every': every});
  Future<void> deleteTopic(int id) => _send('DELETE', '/api/topics/$id');

  Future<Doings> doings() async {
    final data = await _send('GET', '/api/doings') as Map;
    return (
      routines: [
        for (final r in data['routines'] as List)
          Routine(r['id'] as int, r['name'] as String, r['about'] as String,
              enabled: r['enabled'] as bool, timed: (r['at'] as String).isNotEmpty)
      ],
      jobs: [
        for (final j in data['jobs'] as List)
          Job(j['id'] as int, j['goal'] as String,
              status: j['status'] as String, result: j['result'] as String, file: j['file'] as String)
      ],
      step: data['step'] as String,
      alerts: (data['alerts'] as Map).cast<String, bool>(),
    );
  }

  Future<void> runRoutine(int id) => _send('POST', '/api/routines/$id/run', timeout: const Duration(seconds: 60));
  Future<void> switchRoutine(int id, bool on) => _send('PUT', '/api/routines/$id', body: {'on': on});
  Future<void> deleteRoutine(int id) => _send('DELETE', '/api/routines/$id');
  Future<void> deleteJob(int id) => _send('DELETE', '/api/jobs/$id');
  Future<void> switchAlert(String kind, bool on) => _send('PUT', '/api/alerts/$kind', body: {'on': on});

  Future<void> deleteFact(int id) => _send('DELETE', '/api/facts/$id');

  void close() => _http.close(force: true);
}
