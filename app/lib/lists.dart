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
      {super.key, required this.store, required this.load, required this.empty, required this.row, required this.remove});

  final NinesStore store;
  final Future<List<T>> Function(NinesApi) load;
  final String empty;
  final (String title, String? detail) Function(T) row;
  final Future<void> Function(NinesApi, T) remove;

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

  @override
  Widget build(BuildContext context) {
    final items = _items;
    if (_problem.isNotEmpty) return Text(_problem, style: const TextStyle(color: Nine.danger));
    if (items == null) return const LinearProgressIndicator(minHeight: 2);
    if (items.isEmpty) return Text(widget.empty, style: const TextStyle(color: Nine.muted, height: 1.6));
    return Column(children: [for (final item in items) _tile(item)]);
  }

  Widget _tile(T item) {
    final (title, detail) = widget.row(item);
    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.fromLTRB(16, 10, 8, 10),
      decoration: BoxDecoration(
          color: Nine.panel, border: Border.all(color: Nine.line), borderRadius: BorderRadius.circular(12)),
      child: Row(children: [
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            Text(title, textDirection: directionOf(title), style: const TextStyle(fontSize: 15, height: 1.5)),
            if (detail != null) Text(detail, style: const TextStyle(fontSize: 12.5, color: Nine.sand)),
          ]),
        ),
        const SizedBox(width: 8),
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

class MemoryPage extends StatelessWidget {
  const MemoryPage(this.store, {super.key});

  final NinesStore store;

  @override
  Widget build(BuildContext context) => PageFrame(
        title: 'Memory',
        about: 'What 9S remembers about you. Delete anything that is wrong or private.',
        children: [
          _ServerList<Fact>(
            store: store,
            load: (api) => api.facts(),
            empty: 'Nothing yet. Tell 9S about yourself, for example “I study engineering and I like short answers”.',
            row: (f) => (f.text, null),
            remove: (api, f) => api.deleteFact(f.id),
          ),
        ],
      );
}
