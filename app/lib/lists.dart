import 'package:flutter/material.dart';

import 'api.dart';
import 'store.dart';
import 'theme.dart';

/// Shared frame of the Reminders, Memory and Settings pages.
class PageFrame extends StatelessWidget {
  const PageFrame({super.key, required this.title, required this.about, required this.children});

  final String title;
  final String about;
  final List<Widget> children;

  @override
  Widget build(BuildContext context) => Align(
        alignment: Alignment.topCenter,
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 760),
          child: ListView(padding: const EdgeInsets.fromLTRB(24, 32, 24, 32), children: [
            Text(title, style: const TextStyle(fontSize: 24, fontWeight: FontWeight.w600)),
            const SizedBox(height: 6),
            Text(about, style: const TextStyle(color: Nine.muted, height: 1.5)),
            const SizedBox(height: 22),
            ...children,
          ]),
        ),
      );
}

/// A list from the server with a delete button, loaded when the page opens and kept fresh.
class _ServerList<T> extends StatefulWidget {
  const _ServerList(
      {super.key,
      required this.store,
      required this.load,
      required this.empty,
      required this.row,
      required this.remove,
      this.group,
      this.change});

  final NinesStore store;
  final Future<List<T>> Function(NinesApi) load;
  final String empty;
  final (String title, String? detail) Function(T) row;
  final Future<void> Function(NinesApi, T) remove;
  final String Function(T)? group; // a heading; the list has to be sorted by it
  final Future<void> Function(NinesApi, T, String)? change;

  @override
  State<_ServerList<T>> createState() => _ServerListState<T>();
}

class _ServerListState<T> extends State<_ServerList<T>> {
  List<T>? _items;
  String _problem = '';

  @override
  void initState() {
    super.initState();
    widget.store.addListener(_load); // something changed in the chat, so maybe here too
    _load();
  }

  @override
  void dispose() {
    widget.store.removeListener(_load);
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final items = await widget.load(widget.store.api);
      if (mounted) {
        setState(() {
          _items = items;
          _problem = '';
        });
      }
    } on Exception catch (_) {
      if (mounted) setState(() => _problem = "Can't reach 9S right now.");
    }
  }

  Future<void> _remove(T item) async {
    final (title, _) = widget.row(item);
    final sure = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Delete this?'),
        content: Text(title, textDirection: directionOf(title)),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Keep')),
          FilledButton(onPressed: () => Navigator.pop(context, true), child: const Text('Delete')),
        ],
      ),
    );
    if (sure != true) return;
    try {
      await widget.remove(widget.store.api, item);
    } on Exception catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    }
    await _load();
  }

  Future<void> _change(T item) async {
    final (title, _) = widget.row(item);
    final words = TextEditingController(text: title);
    final text = await showDialog<String>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Correct this'),
        content: SizedBox(
            width: 440,
            child: TextField(
                controller: words, autofocus: true, maxLength: 400, maxLines: null, textDirection: directionOf(title))),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(context, words.text.trim()), child: const Text('Save')),
        ],
      ),
    );
    if (text == null || text.isEmpty || text == title) return;
    try {
      await widget.change!(widget.store.api, item, text);
    } on Exception catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    }
    await _load();
  }

  @override
  Widget build(BuildContext context) {
    final items = _items;
    if (_problem.isNotEmpty) return Text(_problem, style: const TextStyle(color: Nine.danger));
    if (items == null) return const LinearProgressIndicator(minHeight: 2);
    if (items.isEmpty) return Text(widget.empty, style: const TextStyle(color: Nine.muted, height: 1.6));
    final group = widget.group;
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      for (final (i, item) in items.indexed) ...[
        if (group != null && (i == 0 || group(items[i - 1]) != group(item)))
          Padding(
              padding: const EdgeInsets.fromLTRB(2, 14, 0, 10),
              child: Text(group(item), style: const TextStyle(color: Nine.muted, fontWeight: FontWeight.w600))),
        _tile(item),
      ]
    ]);
  }

  Widget _tile(T item) {
    final (title, detail) = widget.row(item);
    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.fromLTRB(16, 10, 8, 10),
      decoration: BoxDecoration(
          color: Nine.panel, border: Border.all(color: Nine.line), borderRadius: BorderRadius.circular(4)),
      child: Row(children: [
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            Text(title, textDirection: directionOf(title), style: const TextStyle(fontSize: 15, height: 1.5)),
            if (detail != null) Text(detail, style: const TextStyle(fontSize: 12.5, color: Nine.sand)),
          ]),
        ),
        const SizedBox(width: 8),
        if (widget.change != null)
          IconButton(
              tooltip: 'Correct',
              onPressed: () => _change(item),
              icon: const Icon(Icons.edit_outlined, size: 17, color: Nine.muted)),
        IconButton(
            tooltip: 'Delete',
            onPressed: () => _remove(item),
            icon: const Icon(Icons.close_rounded, size: 18, color: Nine.muted)),
      ]),
    );
  }
}

String formatDue(DateTime due, String repeat, [DateTime? today]) {
  const days = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
  String two(int n) => '$n'.padLeft(2, '0');
  final now = today ?? DateTime.now();
  final clock = '${two(due.hour)}:${two(due.minute)}';
  final away = DateTime.utc(due.year, due.month, due.day).difference(DateTime.utc(now.year, now.month, now.day)).inDays;
  final day = switch (away) {
    0 => 'Today',
    1 => 'Tomorrow',
    > 1 && < 7 => days[due.weekday - 1],
    _ => '${days[due.weekday - 1]} ${due.year}-${two(due.month)}-${two(due.day)}',
  };
  return '$day at $clock${switch (repeat) { 'daily' => ' · every day', 'weekly' => ' · every week', _ => '' }}';
}

class RemindersPage extends StatelessWidget {
  const RemindersPage(this.store, {super.key});

  final NinesStore store;

  @override
  Widget build(BuildContext context) => PageFrame(
        title: 'Reminders',
        about: 'Ask in the chat to add or change one: “remind me tomorrow at 9 to call the bank”.',
        children: [
          _ServerList<Reminder>(
            store: store,
            load: (api) => api.reminders(),
            empty: 'No reminders.',
            row: (r) => (r.text, formatDue(r.due, r.repeat)),
            remove: (api, r) => api.cancelReminder(r.id),
          ),
        ],
      );
}

const _topics = {
  'rule': 'How 9S should behave',
  'about': 'About you',
  'studies': 'Studies',
  'work': 'Work and projects',
  'routine': 'Days and habits',
  'goals': 'Goals',
  'people': 'People',
  'likes': 'What you like',
  'lesson': 'Learned from mistakes',
  'other': 'Other',
};

const _sources = {
  'told': 'You told 9S',
  'interview': 'From an interview',
  'correction': 'You corrected this',
  'test': 'Guessed, and you said it is right',
  'chat': 'Learned from a chat',
  'habit': 'Noticed by itself',
  'mistake': 'You said an answer was wrong',
};

String _topicOf(Fact f) => _topics.containsKey(f.topic) ? f.topic : 'other';

class MemoryPage extends StatelessWidget {
  const MemoryPage(this.store, {super.key, required this.say});

  final NinesStore store;
  final void Function(String) say; // in the chat

  @override
  Widget build(BuildContext context) => PageFrame(
        title: 'Memory',
        about: 'What 9S knows about you. Correct or delete anything that is wrong or private.',
        children: [
          _TrainingCard(store, say),
          _ServerList<Fact>(
            store: store,
            load: (api) async {
              final order = _topics.keys.toList();
              final facts = await api.facts();
              // By topic, and the newest first.
              return facts
                ..sort((a, b) {
                  final topic = order.indexOf(_topicOf(a)).compareTo(order.indexOf(_topicOf(b)));
                  return topic != 0 ? topic : b.id.compareTo(a.id);
                });
            },
            empty: 'Nothing yet. Let 9S interview you, or just tell it about yourself.',
            row: (f) => (f.text, _sources[f.source]),
            group: (f) => _topics[_topicOf(f)]!,
            change: (api, f, text) => api.changeFact(f.id, text),
            remove: (api, f) => api.deleteFact(f.id),
          ),
        ],
      );
}

class _TrainingCard extends StatefulWidget {
  const _TrainingCard(this.store, this.say);

  final NinesStore store;
  final void Function(String) say;

  @override
  State<_TrainingCard> createState() => _TrainingCardState();
}

class _TrainingCardState extends State<_TrainingCard> {
  Training? _training;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final training = await widget.store.api.training();
      if (mounted) setState(() => _training = training);
    } on Exception catch (_) {
      // The list below says that 9S can't be reached.
    }
  }

  @override
  Widget build(BuildContext context) {
    final scores = _training?.scores ?? const [];
    final result = scores.isEmpty
        ? 'Not tested yet.'
        : 'Tests, oldest first: ${[for (final s in scores) '${s.right} of ${s.of}'].join(', ')}';
    return Container(
      margin: const EdgeInsets.only(bottom: 12),
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
          color: Nine.panel, border: Border.all(color: Nine.line), borderRadius: BorderRadius.circular(4)),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        const Text('Help 9S know you better', style: TextStyle(fontSize: 16, fontWeight: FontWeight.w600)),
        const SizedBox(height: 4),
        Text(result, style: const TextStyle(color: Nine.muted, height: 1.5)),
        const SizedBox(height: 12),
        Wrap(spacing: 10, runSpacing: 10, children: [
          FilledButton(onPressed: () => widget.say('/interview'), child: const Text('Interview me')),
          OutlinedButton(onPressed: () => widget.say('/quiz'), child: const Text('Test what 9S knows')),
        ]),
      ]),
    );
  }
}
