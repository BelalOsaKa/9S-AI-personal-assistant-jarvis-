import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'api.dart';
import 'rich_message.dart';
import 'store.dart';
import 'theme.dart';
import 'voice.dart';

class ChatPage extends StatefulWidget {
  const ChatPage(this.store, this.talk, {super.key});

  final NinesStore store;
  final Talk talk;

  @override
  State<ChatPage> createState() => _ChatPageState();
}

class _ChatPageState extends State<ChatPage> {
  final _input = TextEditingController();
  late final _focus = FocusNode(onKeyEvent: _onKey);
  var _direction = TextDirection.ltr;

  NinesStore get store => widget.store;

  @override
  void initState() {
    super.initState();
    _input.addListener(() {
      final d = directionOf(_input.text);
      if (d != _direction) setState(() => _direction = d);
    });
  }

  @override
  void dispose() {
    _input.dispose();
    _focus.dispose();
    super.dispose();
  }

  /// Enter sends, Shift+Enter starts a new line.
  KeyEventResult _onKey(FocusNode node, KeyEvent event) {
    final enter = event.logicalKey == LogicalKeyboardKey.enter || event.logicalKey == LogicalKeyboardKey.numpadEnter;
    if (!enter || HardwareKeyboard.instance.isShiftPressed) return KeyEventResult.ignored;
    if (_input.value.composing.isValid && !_input.value.composing.isCollapsed) return KeyEventResult.ignored;
    if (event is KeyDownEvent) _send();
    return KeyEventResult.handled;
  }

  void _send([String? text]) {
    if (store.thinking || store.link != Link.online) return;
    store.send(text ?? _input.text);
    if (text == null) _input.clear();
    _focus.requestFocus();
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: store,
      builder: (context, _) {
        final messages = store.messages;
        return Column(children: [
          Expanded(
            child: messages.isEmpty
                ? _Empty(store, onTry: (t) => _send(t))
                : SelectionArea(
                    // Reversed, so it opens at the newest message and stays there.
                    child: ListView.builder(
                      reverse: true,
                      padding: const EdgeInsets.fromLTRB(20, 24, 20, 8),
                      itemCount: messages.length + (store.thinking ? 1 : 0),
                      itemBuilder: (context, i) {
                        if (store.thinking && i == 0) return const _Centered(child: _Thinking());
                        final m = messages[messages.length - 1 - (i - (store.thinking ? 1 : 0))];
                        return _Centered(
                            key: ValueKey('${m.id}-${m.created}'), child: _Bubble(m, onLink: store.shell.openLink));
                      },
                    ),
                  ),
          ),
          if (store.asksForYes) _YesNo(messages.last.text, onAnswer: _send),
          _TalkBar(widget.talk),
          _inputBar(),
        ]);
      },
    );
  }

  Widget _inputBar() {
    final ready = store.link == Link.online && !store.thinking;
    return _Centered(
      child: Padding(
        padding: const EdgeInsets.fromLTRB(0, 8, 0, 18),
        child: Row(crossAxisAlignment: CrossAxisAlignment.end, children: [
          Expanded(
            child: TextField(
              controller: _input,
              focusNode: _focus,
              autofocus: true,
              minLines: 1,
              maxLines: 7,
              textDirection: _direction,
              style: const TextStyle(fontSize: 15, height: 1.45),
              decoration: const InputDecoration(
                hintText: 'Message 9S…  ·  اكتب رسالتك…',
                contentPadding: EdgeInsets.symmetric(horizontal: 16, vertical: 14),
              ),
            ),
          ),
          const SizedBox(width: 10),
          if (widget.talk.available) ...[_MicButton(widget.talk), const SizedBox(width: 8)],
          SizedBox(
            height: 50,
            width: 50,
            child: IconButton.filled(
              tooltip: 'Send',
              onPressed: ready ? _send : null,
              style: IconButton.styleFrom(shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12))),
              icon: const Icon(Icons.arrow_upward_rounded),
            ),
          ),
        ]),
      ),
    );
  }
}

/// Keeps text at a comfortable width in a wide window.
class _Centered extends StatelessWidget {
  const _Centered({super.key, required this.child});

  final Widget child;

  @override
  Widget build(BuildContext context) => Center(
        heightFactor: 1,
        child: ConstrainedBox(constraints: const BoxConstraints(maxWidth: 760), child: child),
      );
}

class _Bubble extends StatelessWidget {
  const _Bubble(this.message, {required this.onLink});

  final Message message;
  final void Function(String) onLink;

  static String time(double created) {
    final t = DateTime.fromMillisecondsSinceEpoch((created * 1000).round());
    String two(int n) => '$n'.padLeft(2, '0');
    final now = DateTime.now();
    final clock = '${two(t.hour)}:${two(t.minute)}';
    return DateUtils.isSameDay(t, now) ? clock : '${t.year}-${two(t.month)}-${two(t.day)} $clock';
  }

  @override
  Widget build(BuildContext context) {
    const small = TextStyle(fontSize: 11.5, color: Nine.muted);
    final from = message.channel == 'telegram' ? ' · Telegram' : '';
    if (message.fromUser) {
      return Align(
        alignment: Alignment.centerRight,
        child: Padding(
          padding: const EdgeInsets.only(bottom: 18, left: 80),
          child: Column(crossAxisAlignment: CrossAxisAlignment.end, children: [
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 10),
              decoration: BoxDecoration(color: Nine.mine, borderRadius: BorderRadius.circular(14)),
              child: Text(message.text,
                  textDirection: directionOf(message.text),
                  style: const TextStyle(fontSize: 15, height: 1.5, color: Nine.text)),
            ),
            const SizedBox(height: 4),
            Text('${time(message.created)}$from', style: small),
          ]),
        ),
      );
    }
    final error = message.role == 'error';
    return Padding(
      padding: const EdgeInsets.only(bottom: 18),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          Text(error ? 'Problem' : '9S',
              style: TextStyle(
                  fontSize: 12, letterSpacing: 1, fontWeight: FontWeight.w600, color: error ? Nine.danger : Nine.sand)),
          const SizedBox(width: 8),
          Text('${time(message.created)}$from', style: small),
        ]),
        const SizedBox(height: 4),
        RichMessage(message.text, onLink: onLink),
      ]),
    );
  }
}

class _Thinking extends StatefulWidget {
  const _Thinking();

  @override
  State<_Thinking> createState() => _ThinkingState();
}

class _ThinkingState extends State<_Thinking> with SingleTickerProviderStateMixin {
  late final _blink = AnimationController(vsync: this, duration: const Duration(milliseconds: 900), lowerBound: .35)
    ..repeat(reverse: true);

  @override
  void dispose() {
    _blink.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => Align(
        alignment: Alignment.centerLeft,
        child: Padding(
          padding: const EdgeInsets.only(bottom: 18),
          child: FadeTransition(
              opacity: _blink, child: const Text('9S is thinking…', style: TextStyle(color: Nine.sand, fontSize: 14))),
        ),
      );
}

class _MicButton extends StatelessWidget {
  const _MicButton(this.talk);

  final Talk talk;

  @override
  Widget build(BuildContext context) => ListenableBuilder(
        listenable: talk,
        builder: (context, _) {
          final (icon, tip) = switch (talk.state) {
            TalkState.quiet => (Icons.mic_none_rounded, 'Talk to 9S (Ctrl+Alt+9)'),
            TalkState.listening => (Icons.check_rounded, "I'm done talking"),
            _ => (Icons.stop_rounded, 'Stop'),
          };
          final busy = talk.state != TalkState.quiet;
          return SizedBox(
            height: 50,
            width: 50,
            child: IconButton(
              tooltip: tip,
              onPressed: talk.press,
              style: IconButton.styleFrom(
                backgroundColor: Nine.panel,
                foregroundColor: busy ? Nine.sand : Nine.text,
                side: BorderSide(color: busy ? Nine.sand : Nine.line),
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
              ),
              icon: Icon(icon),
            ),
          );
        },
      );
}

/// What the spoken conversation is doing, with bars that move with your voice.
class _TalkBar extends StatelessWidget {
  const _TalkBar(this.talk);

  final Talk talk;

  @override
  Widget build(BuildContext context) => ListenableBuilder(
        listenable: talk,
        builder: (context, _) {
          final text = switch (talk.state) {
            TalkState.quiet => talk.problem,
            TalkState.listening => 'Listening…  ·  سامعك…',
            TalkState.understanding => 'Understanding…',
            TalkState.answering => '',
            TalkState.speaking => 'Speaking. Say “9S” or press stop to interrupt.',
          };
          if (text.isEmpty) return const SizedBox.shrink();
          return _Centered(
            child: Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Row(children: [
                if (talk.state == TalkState.listening) ...[
                  for (final share in const [.5, .8, 1.0, .7, .45])
                    AnimatedContainer(
                      duration: const Duration(milliseconds: 100),
                      margin: const EdgeInsets.only(right: 3),
                      width: 3,
                      height: 4 + 20 * talk.level * share,
                      decoration: BoxDecoration(color: Nine.sand, borderRadius: BorderRadius.circular(2)),
                    ),
                  const SizedBox(width: 8),
                ],
                Expanded(
                  child: Text(text,
                      style: TextStyle(
                          fontSize: 13.5, color: talk.state == TalkState.quiet ? Nine.danger : Nine.sand)),
                ),
              ]),
            ),
          );
        },
      );
}

class _YesNo extends StatelessWidget {
  const _YesNo(this.question, {required this.onAnswer});

  final String question;
  final void Function(String) onAnswer;

  @override
  Widget build(BuildContext context) {
    final arabic = question.contains('«نعم»');
    return _Centered(
      child: Row(children: [
        FilledButton(
            onPressed: () => onAnswer(arabic ? 'نعم' : 'yes'), child: Text(arabic ? 'نعم، نفّذ' : 'Yes, do it')),
        const SizedBox(width: 10),
        OutlinedButton(onPressed: () => onAnswer(arabic ? 'لا' : 'no'), child: Text(arabic ? 'لا، إلغاء' : 'No, cancel')),
      ]),
    );
  }
}

class _Empty extends StatelessWidget {
  const _Empty(this.store, {required this.onTry});

  final NinesStore store;
  final void Function(String) onTry;

  static const _ideas = [
    'فكرني أذاكر بكرة الساعة ٨ بالليل',
    'What can you do?',
    'ابحث عن آخر أخبار الذكاء الاصطناعي',
  ];

  @override
  Widget build(BuildContext context) {
    final online = store.link == Link.online;
    return Center(
      child: SingleChildScrollView(
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          const Text('9S', style: TextStyle(fontSize: 44, fontWeight: FontWeight.w600, letterSpacing: 6, color: Nine.sand)),
          const SizedBox(height: 10),
          Text(
            online ? 'How can I help?  ·  أقدر أساعدك في إيه؟' : _waiting(store),
            textAlign: TextAlign.center,
            style: const TextStyle(color: Nine.muted, fontSize: 15),
          ),
          if (online) ...[
            const SizedBox(height: 26),
            Wrap(spacing: 10, runSpacing: 10, alignment: WrapAlignment.center, children: [
              for (final idea in _ideas)
                OutlinedButton(onPressed: () => onTry(idea), child: Text(idea, textDirection: directionOf(idea))),
            ]),
          ],
        ]),
      ),
    );
  }

  static String _waiting(NinesStore store) => switch (store.link) {
        Link.connecting => 'Connecting…',
        Link.waking => 'Starting 9S on this computer…',
        _ => store.problem,
      };
}
