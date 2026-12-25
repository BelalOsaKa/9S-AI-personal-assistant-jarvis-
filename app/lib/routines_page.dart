import 'dart:async';

import 'package:flutter/material.dart';

import 'api.dart';
import 'avatar.dart' show plainText;
import 'lists.dart';
import 'store.dart';
import 'theme.dart';

const _alerts = {
  'battery': ('Battery is low', 'At 20% and 10%.'),
  'disk': ('A drive is nearly full', 'Under 5 GB free, at most once a week.'),
  'dates': ('Exams, deadlines and trips', 'On the day and the day before, from what 9S remembers.'),
  'events': ('Calendar events', '15 minutes before they start.'),
  'mail': ('Important emails', 'The ones that Gmail marks as important.'),
};

const _examples = [
  'When I say study mode, set the volume to 20, hold your warnings for 50 minutes, and remind me in 50 minutes to take a break',
  'لما أقول وضع المذاكرة، خلي الصوت 20، وبلاش تنبيهات 50 دقيقة، وفكرني بعد 50 دقيقة آخد راحة',
];

/// What 9S does by itself: routines, work in the background, and warnings.
class RoutinesPage extends StatefulWidget {
  const RoutinesPage(this.store, {super.key, required this.say});

  final NinesStore store;
  final void Function(String) say; // in the chat

  @override
  State<RoutinesPage> createState() => _RoutinesPageState();
}

class _RoutinesPageState extends State<RoutinesPage> {
  Doings? _doings;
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
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final doings = await widget.store.api.doings();
      if (mounted) {
        setState(() {
          _doings = doings;
          _problem = '';
        });
      }
    } on Exception catch (_) {
      if (mounted) setState(() => _problem = "Can't reach 9S right now.");
    }
  }

  Future<void> _do(Future<void> Function(NinesApi) work) async {
    try {
      await work(widget.store.api);
    } on Exception catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    }
    await _load();
  }

  Future<void> _delete(String title, String name, Future<void> Function(NinesApi) work) async {
    final sure = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text(title),
        content: Text(name, textDirection: directionOf(name)),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Keep')),
          FilledButton(onPressed: () => Navigator.pop(context, true), child: const Text('Delete')),
        ],
      ),
    );
    if (sure == true) await _do(work);
  }

  Widget _heading(String text, String about) => Padding(
        padding: const EdgeInsets.only(top: 8, bottom: 12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(text, style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w600)),
          const SizedBox(height: 4),
          Text(about, style: const TextStyle(color: Nine.muted, height: 1.5)),
        ]),
      );

  Widget _card(String title, String detail, List<Widget> buttons, {Color color = Nine.muted}) => Container(
        margin: const EdgeInsets.only(bottom: 10),
        padding: const EdgeInsets.fromLTRB(16, 10, 8, 10),
        decoration: BoxDecoration(
            color: Nine.panel, border: Border.all(color: Nine.line), borderRadius: BorderRadius.circular(4)),
        child: Row(children: [
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              Text(title, textDirection: directionOf(title), style: const TextStyle(fontSize: 15, height: 1.5)),
              if (detail.isNotEmpty)
                Text(detail,
                    textDirection: directionOf(detail),
                    maxLines: 5,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(fontSize: 12.5, color: color, height: 1.5)),
            ]),
          ),
          const SizedBox(width: 8),
          ...buttons,
        ]),
      );

  Widget _icon(IconData icon, String tip, VoidCallback press) =>
      IconButton(tooltip: tip, onPressed: press, icon: Icon(icon, size: 19, color: Nine.muted));

  @override
  Widget build(BuildContext context) {
    final doings = _doings;
    return PageFrame(
      title: 'Routines',
      about: 'What 9S does by itself. Tell it in the chat to add or change a routine.',
      children: [
        if (_problem.isNotEmpty)
          Text(_problem, style: const TextStyle(color: Nine.danger))
        else if (doings == null)
          const LinearProgressIndicator(minHeight: 2)
        else ...[
          if (doings.routines.isEmpty) ...[
            const Text('No routines yet. Press an example to try it:', style: TextStyle(color: Nine.muted, height: 1.6)),
            const SizedBox(height: 10),
            for (final example in _examples)
              Padding(
                padding: const EdgeInsets.only(bottom: 10),
                child: OutlinedButton(
                  onPressed: () => widget.say(example),
                  child: Padding(
                      padding: const EdgeInsets.symmetric(vertical: 10),
                      child: Text(example, textDirection: directionOf(example), style: const TextStyle(height: 1.5))),
                ),
              ),
          ],
          for (final r in doings.routines)
            _card(r.name, r.about, [
              if (r.timed)
                Tooltip(
                    message: 'Starts by itself',
                    child: Switch(value: r.enabled, onChanged: (on) => _do((api) => api.switchRoutine(r.id, on)))),
              _icon(Icons.play_arrow_rounded, 'Start now', () => _do((api) => api.runRoutine(r.id))),
              _icon(Icons.close_rounded, 'Delete',
                  () => _delete('Delete this routine?', r.name, (api) => api.deleteRoutine(r.id))),
            ]),
          const SizedBox(height: 14),
          _heading('Work in the background',
              'For longer work, say for example “compare the best laptops under 30,000 pounds and write me a report”.'),
          for (final j in doings.jobs)
            _card(
                j.goal,
                switch (j.status) {
                  'working' => doings.step.isEmpty ? 'Working…' : '${doings.step}…',
                  'waiting' => 'Waiting for its turn',
                  'stopped' => 'Stopped',
                  _ => j.file.isNotEmpty ? j.file : plainText(j.result),
                },
                [
                  j.active
                      ? _icon(Icons.stop_rounded, 'Stop', () => _do((api) => api.deleteJob(j.id)))
                      : _icon(Icons.close_rounded, 'Delete',
                          () => _delete('Delete this from the list?', j.goal, (api) => api.deleteJob(j.id))),
                ],
                color: j.active ? Nine.sand : j.status == 'failed' ? Nine.danger : Nine.muted),
          const SizedBox(height: 14),
          _heading('Warnings', 'Except for the battery and your calendar, 9S stays quiet from 23:00 to 7:00.'),
          for (final MapEntry(key: kind, value: (title, about)) in _alerts.entries)
            if (doings.alerts[kind] case final on?)
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: Text(title),
                subtitle: Text(about, style: const TextStyle(color: Nine.muted, height: 1.5)),
                value: on,
                onChanged: (on) => _do((api) => api.switchAlert(kind, on)),
              ),
        ],
      ],
    );
  }
}
