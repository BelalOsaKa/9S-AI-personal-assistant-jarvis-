import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:nines_app/api.dart';

// Apart from app_test.dart, because Flutter blocks real connections in files with widget tests.
void main() {
  test('the real connection: headers, Arabic, errors and redirects', () async {
    final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    final seen = <String>[];
    server.listen((request) async {
      seen.add('${request.method} ${request.uri} ${request.headers.value('authorization')}');
      final body = await utf8.decoder.bind(request).join();
      final response = request.response;
      if (request.uri.path == '/api/chat') {
        final message = (jsonDecode(body) as Map)['message'];
        response.headers.contentType = ContentType.json;
        response.add(utf8.encode(jsonEncode({'reply': 'قلت: $message', 'saved': true})));
      } else if (request.uri.path == '/api/status') {
        response.statusCode = 401;
        response.write('{"detail": "Wrong or missing password."}');
      } else if (request.uri.path == '/api/facts') {
        response
          ..statusCode = 302
          ..headers.set('location', 'http://localhost:1/steal');
      } else {
        response.write('<html>');
      }
      await response.close();
    });
    final api = NinesApi('http://127.0.0.1:${server.port}', 'pw');
    expect((await api.chat('أهلا')).text, 'قلت: أهلا');
    expect(seen.single, 'POST /api/chat Bearer pw');
    await expectLater(api.status(), throwsA(isA<ApiException>().having((e) => e.wrongPassword, 'locked', true)));
    await expectLater(api.facts(), throwsA(isA<ApiException>()));
    await expectLater(api.sync(0), throwsA(isA<ApiException>()));
    expect(seen.length, 4);
    api.close();
    await server.close(force: true);
  });
}
