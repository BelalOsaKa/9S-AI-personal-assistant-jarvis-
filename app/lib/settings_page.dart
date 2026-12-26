import 'package:flutter/material.dart';

import 'api.dart';
import 'avatar.dart';
import 'brain.dart';
import 'lists.dart';
import 'store.dart';
import 'theme.dart';
import 'voice.dart';

class SettingsPage extends StatefulWidget {
  const SettingsPage(this.store, this.talk, this.avatar, {super.key});

  final NinesStore store;
  final Talk talk;
  final Avatar avatar;

  @override
  State<SettingsPage> createState() => _SettingsPageState();
}

class _SettingsPageState extends State<SettingsPage> {
  late final _address = TextEditingController(text: widget.store.settings.address);
  late final _password = TextEditingController(text: widget.store.settings.password);
  late final _folder = TextEditingController(text: Brain.find(widget.store.settings.brainFolder) ?? '');
  String? _addressProblem;
  String? _folderProblem;
  bool? _startsWithSystem;
  bool _shortcut = true;

  @override
  void initState() {
    super.initState();
    widget.talk.port.hasShortcut().then((on) {
      if (mounted) setState(() => _shortcut = on);
    });
    widget.store.shell.startsWithSystem().then((on) {
      if (mounted) setState(() => _startsWithSystem = on);
    });
  }

  Widget _switch(String title, String help, bool? value, Future<void> Function(bool) change) => SwitchListTile(
        contentPadding: EdgeInsets.zero,
        title: Text(title),
        subtitle: Text(help, style: const TextStyle(color: Nine.muted, height: 1.5)),
        value: value ?? false,
        onChanged: value == null ? null : change,
      );

  Widget _voice() => ListenableBuilder(
        listenable: widget.talk,
        builder: (context, _) => Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          const Text('Voice', style: TextStyle(fontSize: 17, fontWeight: FontWeight.w600)),
          const SizedBox(height: 6),
          Text(
            '${_shortcut ? 'Press Ctrl+Alt+9 anywhere, or the microphone in the chat, and talk.' : 'Press the microphone in the chat and talk. Another program already uses Ctrl+Alt+9.'}'
            ' What you say is sent to the free AI service (Google or Groq) to become text, so don\'t say passwords.',
            style: const TextStyle(color: Nine.muted, height: 1.5),
          ),
          const SizedBox(height: 8),
          _switch(
              'Answer when I say “9S”',
              'Keeps the microphone on. This computer listens for the phrase by itself: nothing is saved, and nothing is sent until you say it.',
              widget.talk.wakeWordOn,
              widget.talk.setWakeWord),
          if (widget.talk.problem.isNotEmpty) Text(widget.talk.problem, style: const TextStyle(color: Nine.danger)),
          _switch(
              'Keep listening after an answer',
              'Until you say “thanks, that\'s all” or “خلاص شكراً”, or say nothing for five minutes. What it hears meanwhile is sent to be written down, like your orders.',
              widget.store.settings.keepListening, (on) async {
            setState(() => widget.store.settings.keepListening = on);
            widget.store.settings.save();
          }),
          _switch('Moving core', 'Off shows a still picture of it, which is easier on the battery.', widget.store.settings.moving, (on) async {
            setState(() => widget.store.settings.moving = on);
            widget.store.settings.save();
          }),
          _switch('Read answers aloud', 'Only when you asked by voice.', widget.store.settings.speakAnswers, (on) async {
            setState(() => widget.store.settings.speakAnswers = on);
            widget.store.settings.save();
            await widget.talk.updateGreeting();
          }),
          const SizedBox(height: 6),
          Wrap(spacing: 8, runSpacing: 8, crossAxisAlignment: WrapCrossAlignment.center, children: [
            for (final MapEntry(key: name, value: about) in {...naturalVoices, '': 'works offline'}.entries)
              ChoiceChip(
                label: Text('${name.isEmpty ? 'Windows' : name} · $about'),
                selected: widget.store.settings.voice == name,
                onSelected: (_) async {
                  setState(() => widget.store.settings.voice = name);
                  widget.store.settings.save();
                  await widget.talk.updateGreeting();
                  await widget.talk.tryVoice();
                },
              ),
          ]),
          const SizedBox(height: 6),
          const Text('Choose a voice to hear it. The natural ones are made by Google, so the answers it reads go there.',
              style: TextStyle(color: Nine.muted, height: 1.5)),
        ]),
      );

  @override
  void dispose() {
    _address.dispose();
    _password.dispose();
    _folder.dispose();
    super.dispose();
  }

  void _save() {
    final folder = _folder.text.trim().replaceAll('"', '');
    setState(() {
      _addressProblem = addressProblem(_address.text);
      _folderProblem = folder.isEmpty || Brain.isBrainFolder(folder) ? null : "9S isn't in that folder.";
    });
    if (_addressProblem != null || _folderProblem != null) return;
    final settings = widget.store.settings;
    // Another server has its own message numbers, so start counting again.
    if (settings.address != _address.text.trim()) settings.lastSeen = 0;
    settings
      ..address = _address.text.trim()
      ..password = _password.text.trim()
      ..brainFolder = folder
      ..save();
    widget.store.reconnect();
  }

  Widget _field(String label, TextEditingController controller, String help, {String? problem, bool hidden = false}) =>
      Padding(
        padding: const EdgeInsets.only(bottom: 18),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(label, style: const TextStyle(fontWeight: FontWeight.w600)),
          const SizedBox(height: 8),
          TextField(
            controller: controller,
            obscureText: hidden,
            onSubmitted: (_) => _save(),
            decoration: InputDecoration(isDense: true, errorText: problem, errorMaxLines: 3),
          ),
          const SizedBox(height: 6),
          Text(help, style: const TextStyle(color: Nine.muted, fontSize: 12.5, height: 1.5)),
        ]),
      );

  @override
  Widget build(BuildContext context) {
    return PageFrame(
      title: 'Settings',
      about: 'All your devices talk to one 9S, so they share the same chat, memory and reminders.',
      children: [
        _field('9S address', _address,
            'Keep http://localhost:8909 if 9S runs on this computer. On other devices, enter the address of the one it runs on.',
            problem: _addressProblem),
        _field('Password', _password, 'WEB_TOKEN from the .env file. Not needed on the computer 9S runs on, if it is empty there.',
            hidden: true),
        _field('9S folder', _folder, 'Only for the computer 9S runs on: the app starts it from here by itself.',
            problem: _folderProblem),
        Row(children: [
          FilledButton(onPressed: _save, child: const Text('Save and connect')),
          const SizedBox(width: 16),
          Expanded(
            child: ListenableBuilder(
              listenable: widget.store,
              builder: (context, _) => Text(
                widget.store.link == Link.online ? 'Connected' : widget.store.problem,
                style: TextStyle(color: widget.store.link == Link.online ? Nine.good : Nine.muted),
              ),
            ),
          ),
        ]),
        if (widget.talk.available) ...[
          const Padding(padding: EdgeInsets.symmetric(vertical: 24), child: Divider()),
          _voice(),
        ],
        if (widget.avatar.folder != null) ...[
          const Padding(padding: EdgeInsets.symmetric(vertical: 24), child: Divider()),
          _switch('Show 9S on the desktop', 'Click it to talk, drag it to move it, right-click it for its size. Say "hide" to hide it, and call it to bring it back.',
              widget.store.settings.avatar, (on) async {
            await widget.avatar.setOn(on);
            if (mounted) setState(() {});
          }),
        ],
        if (widget.store.shell.canStartWithSystem) ...[
          const Padding(padding: EdgeInsets.symmetric(vertical: 24), child: Divider()),
          _switch('Start with Windows', '9S waits quietly next to the clock, so reminders always arrive.', _startsWithSystem,
              (on) async {
            final now = await widget.store.shell.setStartsWithSystem(on);
            if (mounted) setState(() => _startsWithSystem = now);
          }),
        ],
      ],
    );
  }
}
