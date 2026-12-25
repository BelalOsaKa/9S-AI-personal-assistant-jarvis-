import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:nines_app/core.dart';
import 'package:nines_app/store.dart';
import 'package:nines_app/voice.dart';

import 'app_test.dart' show FakePort, FakeShell, tempSettings;

void main() {
  test('every line stays on the screen in every mood', () {
    final model = CoreModel();
    expect(model.count * 4, lessThan(65536)); // more than this can't be numbered
    for (final mood in CoreMood.values) {
      for (var i = 0; i < 90; i++) {
        model.step(1 / 30, mood, i.isEven ? 1 : 0);
      }
      model
        ..yaw += 1
        ..project(500, 400, 300, 1);
      for (final p in model.positions) {
        if (!p.isFinite || p.abs() > 2500) fail('$mood: $p');
      }
      final lit = model.colors.where((c) => c & 0xFFFFFF != 0).length;
      expect(lit, greaterThan(model.count), reason: '$mood');
    }
  });

  test('it builds itself up from nothing', () {
    final model = CoreModel()..project(0, 0, 100, 1);
    expect(model.colors.every((c) => c == 0), isTrue);
    for (var i = 0; i < 300; i++) {
      model.step(1 / 60, CoreMood.idle, 0);
    }
    model.project(0, 0, 100, 1);
    expect(model.colors.where((c) => c == 0), isEmpty);
  });

  testWidgets('it follows what 9S does, and rests when asked to', (tester) async {
    final store = NinesStore(tempSettings(), FakeShell());
    final talk = Talk(store, FakePort());
    expect(coreMoodOf(store, talk), CoreMood.starting);
    store.link = Link.offline;
    expect(coreMoodOf(store, talk), CoreMood.offline);
    store.link = Link.online;
    expect(coreMoodOf(store, talk), CoreMood.idle);
    store.thinking = true;
    expect(coreMoodOf(store, talk), CoreMood.thinking);
    talk.state = TalkState.listening;
    expect(coreMoodOf(store, talk), CoreMood.listening);

    var taps = 0;
    Widget core(bool moving) => MaterialApp(home: CoreView(store, talk, moving: moving, onTap: () => taps++));
    await tester.pumpWidget(core(true));
    var pictures = 0;
    tester.binding.addPersistentFrameCallback((_) => pictures++);
    Future<int> count() async {
      pictures = 0;
      for (var i = 0; i < 1000; i++) {
        await tester.pump(const Duration(milliseconds: 1));
      }
      return pictures;
    }

    expect(await count(), inInclusiveRange(50, 65)); // listening
    talk.state = TalkState.quiet;
    store.thinking = false;
    expect(await count(), inInclusiveRange(30, 42));
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    expect(await count(), lessThan(17)); // another window is in front
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
    expect(await count(), 0); // in the tray
    tester.binding
      ..handleAppLifecycleStateChanged(AppLifecycleState.inactive)
      ..handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    expect(await count(), greaterThan(30));
    await tester.tap(find.byType(CoreView));
    await tester.drag(find.byType(CoreView), const Offset(120, 30)); // turns it, and isn't a click
    await tester.pump(const Duration(seconds: 1));
    expect(taps, 1);
    await tester.pumpWidget(core(false));
    await tester.pumpAndSettle();
    expect(tester.binding.hasScheduledFrame, isFalse);
    await tester.pumpWidget(const SizedBox());
  });
}
