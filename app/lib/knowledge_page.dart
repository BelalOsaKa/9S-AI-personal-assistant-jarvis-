import 'dart:async';

import 'package:flutter/material.dart';

import 'api.dart';
import 'lists.dart';
import 'store.dart';
import 'theme.dart';

/// What 9S studied on the internet, with its sources.
class KnowledgePage extends StatefulWidget {
  const KnowledgePage(this.store, {super.key});

  final NinesStore store;

  @override
  State<KnowledgePage> createState() => _KnowledgePageState();
}

class _KnowledgePageState extends State<KnowledgePage> {
  final _words = TextEditingController();
  List<Topic>? _topics;
  String _now = '';
  String _problem = '';
  Timer? _timer;

  @override
  void initState() {
    super.initState();
    _load();
    _timer = Timer.periodic(const Duration(seconds: 3), (_) => _load());
  }

  @override
  void dispose() {
    _timer?.cancel();
    _words.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final (topics, now) = await widget.store.api.topics();
      if (!mounted) return;
      setState(() {
        _topics = topics;
        _now = now;
        _problem = '';
      });
    } on Exception catch (_) {
      if (mounted) setState(() => _problem = "Can't reach 9S right now.");
    }
  }

  Future<bool> _do(Future<void> Function(NinesApi) work) async {
    var worked = true;
    try {
      await work(widget.store.api);
    } on Exception catch (e) {
      worked = false;
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    }
    await _load();
    return worked;
  }

  Future<void> _study() async {
    final topic = _words.text.trim();
    if (topic.length < 2) return;
    if (await _do((api) => api.study(topic)) && mounted) _words.clear();
  }

  Future<void> _delete(Topic t) async {
    final sure = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Forget this topic?'),
        content: Text(t.name, textDirection: directionOf(t.name)),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Keep')),
          FilledButton(onPressed: () => Navigator.pop(context, true), child: const Text('Forget')),
        ],
      ),
    );
    if (sure == true) await _do((api) => api.deleteTopic(t.id));
  }

  String _state(Topic t) {
    if (t.status == 'studying') return _now.isEmpty ? 'Studying…' : '$_now…';
    if (t.status == 'waiting') return t.problem.isEmpty ? 'Waiting to start' : t.problem;
    if (t.problem.isNotEmpty) return t.problem;
    final day = t.studied;
    final date = day == null ? '' : '${day.year}-${'${day.month}'.padLeft(2, '0')}-${'${day.day}'.padLeft(2, '0')}';
    return '${t.sources.length} sources · ${t.notes.length} notes · $date';
  }

  @override
  Widget build(BuildContext context) {
    final topics = _topics;
    return PageFrame(
      title: 'Knowledge',
      about: 'Give 9S a topic, or links to pages. It reads good pages about it, remembers them with links, and answers from them.',
      children: [
        Row(children: [
          Expanded(
            child: TextField(
              controller: _words,
              maxLength: 500,
              onSubmitted: (_) => _study(),
              decoration: const InputDecoration(hintText: 'For example: how solar cells work', counterText: ''),
            ),
          ),
          const SizedBox(width: 10),
          FilledButton(onPressed: _study, child: const Text('Study')),
        ]),
        const SizedBox(height: 18),
        if (_problem.isNotEmpty)
          Text(_problem, style: const TextStyle(color: Nine.danger))
        else if (topics == null)
          const LinearProgressIndicator(minHeight: 2)
        else if (topics.isEmpty)
          const Text('Nothing yet. You can also say “study how solar cells work” in the chat.',
              style: TextStyle(color: Nine.muted, height: 1.6))
        else
          for (final t in topics) _tile(t),
      ],
    );
  }

  Widget _tile(Topic t) {
    final busy = t.status == 'studying' || t.status == 'waiting';
    return Container(
      key: ValueKey(t.id),
      margin: const EdgeInsets.only(bottom: 10),
      clipBehavior: Clip.antiAlias,
      decoration: BoxDecoration(
          color: Nine.panel, border: Border.all(color: Nine.line), borderRadius: BorderRadius.circular(12)),
      child: Material(
        type: MaterialType.transparency,
        child: ExpansionTile(
          shape: const Border(),
          iconColor: Nine.muted,
          collapsedIconColor: Nine.muted,
          childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 14),
          expandedCrossAxisAlignment: CrossAxisAlignment.stretch,
          title: Text(t.name, textDirection: directionOf(t.name), style: const TextStyle(fontSize: 15, height: 1.5)),
          subtitle: Text(_state(t),
              textDirection: directionOf(_state(t)),
              style: TextStyle(fontSize: 12.5, color: t.problem.isNotEmpty && !busy ? Nine.danger : Nine.sand)),
          children: [
            if (t.overview.isNotEmpty)
              SelectableText(t.overview, textDirection: directionOf(t.overview), style: const TextStyle(height: 1.6)),
            if (t.sources.isNotEmpty) _heading('Sources'),
            for (final s in t.sources)
              Align(
                alignment: Alignment.centerLeft,
                child: Tooltip(
                  message: s.url,
                  child: TextButton(
                    onPressed: () => widget.store.shell.openLink(s.url),
                    child: Text('${s.title.isEmpty ? s.url : s.title} (${Uri.tryParse(s.url)?.host ?? ''})',
                        overflow: TextOverflow.ellipsis),
                  ),
                ),
              ),
            if (t.notes.isNotEmpty) _heading('Notes'),
            for (final n in t.notes)
              Padding(
                padding: const EdgeInsets.only(bottom: 6),
                child: Text('• $n', textDirection: directionOf(n), style: const TextStyle(color: Nine.muted, height: 1.5)),
              ),
            const SizedBox(height: 10),
            Wrap(spacing: 10, runSpacing: 10, crossAxisAlignment: WrapCrossAlignment.center, children: [
              DropdownButton<int>(
                value: const {0, 7, 30}.contains(t.every) ? t.every : 0,
                underline: const SizedBox(),
                dropdownColor: Nine.panel,
                items: const [
                  DropdownMenuItem(value: 0, child: Text("Don't update")),
                  DropdownMenuItem(value: 7, child: Text('Update every week')),
                  DropdownMenuItem(value: 30, child: Text('Update every month')),
                ],
                onChanged: (days) => _do((api) => api.updateTopic(t.id, days!)),
              ),
              OutlinedButton(onPressed: busy ? null : () => _do((api) => api.studyAgain(t.id)), child: const Text('Read again now')),
              TextButton(onPressed: () => _delete(t), child: const Text('Forget')),
            ]),
          ],
        ),
      ),
    );
  }

  Widget _heading(String text) => Padding(
      padding: const EdgeInsets.only(top: 14, bottom: 6),
      child: Text(text, style: const TextStyle(color: Nine.muted, fontWeight: FontWeight.w600)));
}
