import 'dart:async';

import 'package:flutter/material.dart';

import 'avatar.dart';
import 'chat_page.dart';
import 'knowledge_page.dart';
import 'lists.dart';
import 'settings.dart';
import 'settings_page.dart';
import 'shell.dart';
import 'store.dart';
import 'theme.dart';
import 'voice.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  final shell = Shell();
  final store = NinesStore(AppSettings.load(), shell);
  shell
    ..onQuit = store.shutDown
    ..listen();
  store.start();
  final talk = Talk(store, VoicePort());
  unawaited(talk.start());
  final avatar = Avatar(store, talk, AvatarPort());
  unawaited(avatar.start());
  runApp(NinesApp(store, talk, avatar));
}

class NinesApp extends StatelessWidget {
  const NinesApp(this.store, this.talk, this.avatar, {super.key});

  final NinesStore store;
  final Talk talk;
  final Avatar avatar;

  @override
  Widget build(BuildContext context) => MaterialApp(
        title: '9S',
        debugShowCheckedModeBanner: false,
        theme: Nine.theme(),
        home: Home(store, talk, avatar),
      );
}

class Home extends StatefulWidget {
  const Home(this.store, this.talk, this.avatar, {super.key});

  final NinesStore store;
  final Talk talk;
  final Avatar avatar;

  @override
  State<Home> createState() => _HomeState();
}

class _HomeState extends State<Home> {
  var _page = 0;

  static const _pages = [
    (Icons.chat_bubble_outline_rounded, 'Chat'),
    (Icons.alarm_rounded, 'Reminders'),
    (Icons.bookmark_border_rounded, 'Memory'),
    (Icons.school_outlined, 'Knowledge'),
    (Icons.tune_rounded, 'Settings'),
  ];

  void _say(String text) {
    setState(() => _page = 0);
    unawaited(widget.store.send(text));
  }

  void _newChat() => _say('/reset');

  @override
  Widget build(BuildContext context) {
    final wide = MediaQuery.sizeOf(context).width >= 720;
    // The chat stays alive in the background, so a half-written message isn't lost.
    final body = Stack(children: [
      Offstage(offstage: _page != 0, child: TickerMode(enabled: _page == 0, child: ChatPage(widget.store, widget.talk))),
      if (_page == 1) RemindersPage(widget.store),
      if (_page == 2) MemoryPage(widget.store, say: _say),
      if (_page == 3) KnowledgePage(widget.store),
      if (_page == 4) SettingsPage(widget.store, widget.talk, widget.avatar),
    ]);
    return Scaffold(
      body: SafeArea(
        child: wide
            ? Row(children: [_sidebar(), const VerticalDivider(width: 1), Expanded(child: body)])
            : Column(children: [
                Padding(
                  padding: const EdgeInsets.fromLTRB(20, 12, 12, 8),
                  child: Row(children: [
                    const _Mark(size: 20),
                    const SizedBox(width: 14),
                    Expanded(child: _Status(widget.store)),
                    IconButton(tooltip: 'New chat', onPressed: _newChat, icon: const Icon(Icons.add_rounded)),
                  ]),
                ),
                const Divider(),
                Expanded(child: body),
              ]),
      ),
      bottomNavigationBar: wide
          ? null
          : NavigationBar(
              height: 62,
              backgroundColor: Nine.side,
              selectedIndex: _page,
              onDestinationSelected: (i) => setState(() => _page = i),
              destinations: [for (final (icon, name) in _pages) NavigationDestination(icon: Icon(icon), label: name)],
            ),
    );
  }

  Widget _sidebar() => Container(
        width: 212,
        color: Nine.side,
        padding: const EdgeInsets.fromLTRB(12, 22, 12, 16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          const Padding(padding: EdgeInsets.only(left: 12), child: _Mark(size: 26)),
          const SizedBox(height: 22),
          OutlinedButton.icon(
              onPressed: _newChat, icon: const Icon(Icons.add_rounded, size: 18), label: const Text('New chat')),
          const SizedBox(height: 14),
          for (final (i, (icon, name)) in _pages.indexed)
            Padding(
              padding: const EdgeInsets.only(bottom: 2),
              child: TextButton.icon(
                onPressed: () => setState(() => _page = i),
                style: TextButton.styleFrom(
                  alignment: Alignment.centerLeft,
                  padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 15),
                  foregroundColor: i == _page ? Nine.sand : Nine.muted,
                  backgroundColor: i == _page ? Nine.panel : null,
                  shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
                ),
                icon: Icon(icon, size: 18),
                label: Text(name),
              ),
            ),
          const Spacer(),
          Padding(padding: const EdgeInsets.symmetric(horizontal: 12), child: _Status(widget.store)),
        ]),
      );
}

class _Mark extends StatelessWidget {
  const _Mark({required this.size});

  final double size;

  @override
  Widget build(BuildContext context) => Text('9S',
      style: TextStyle(fontSize: size, fontWeight: FontWeight.w600, letterSpacing: size / 8, color: Nine.sand));
}

class _Status extends StatelessWidget {
  const _Status(this.store);

  final NinesStore store;

  @override
  Widget build(BuildContext context) => ListenableBuilder(
        listenable: store,
        builder: (context, _) {
          final (color, text) = switch (store.link) {
            Link.online when store.providers.isEmpty => (Nine.danger, 'No AI key in .env'),
            Link.online => (Nine.good, 'Online'),
            Link.connecting => (Nine.muted, 'Connecting…'),
            Link.waking => (Nine.sand, 'Starting 9S…'),
            Link.offline => (Nine.danger, 'Offline'),
            Link.locked => (Nine.danger, 'Password needed'),
          };
          return Tooltip(
            message: store.problem,
            child: Row(children: [
              Container(width: 8, height: 8, decoration: BoxDecoration(color: color, shape: BoxShape.circle)),
              const SizedBox(width: 9),
              Flexible(
                  child: Text(text,
                      overflow: TextOverflow.ellipsis, style: const TextStyle(color: Nine.muted, fontSize: 13))),
            ]),
          );
        },
      );
}
