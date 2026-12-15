import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';

import 'theme.dart';

enum BlockKind { text, heading, bullet, code, note }

/// A piece of an answer. Notes are the lines 9S's own code adds (they start with "▸ ").
class Block {
  const Block(this.kind, this.text, [this.marker = '•']);

  final BlockKind kind;
  final String text;
  final String marker;
}

/// The small part of Markdown that AIs use in chat.
List<Block> parseBlocks(String source) {
  final blocks = <Block>[];
  final code = <String>[];
  var inCode = false;
  for (final line in source.split('\n')) {
    if (line.trimLeft().startsWith('```')) {
      if (inCode) blocks.add(Block(BlockKind.code, code.join('\n')));
      code.clear();
      inCode = !inCode;
      continue;
    }
    if (inCode) {
      code.add(line);
      continue;
    }
    final t = line.trim();
    if (t.isEmpty) continue;
    final bullet = RegExp(r'^(?:[-*•]|(\d{1,3})[.)])\s+(.*)$').firstMatch(t);
    final heading = RegExp(r'^#{1,6}\s+(.*)$').firstMatch(t);
    if (t.startsWith('▸ ')) {
      blocks.add(Block(BlockKind.note, t.substring(2)));
    } else if (heading != null) {
      blocks.add(Block(BlockKind.heading, heading[1]!));
    } else if (bullet != null) {
      blocks.add(Block(BlockKind.bullet, bullet[2]!, bullet[1] == null ? '•' : '${bullet[1]}.'));
    } else {
      blocks.add(Block(BlockKind.text, t));
    }
  }
  if (inCode && code.isNotEmpty) blocks.add(Block(BlockKind.code, code.join('\n')));
  return blocks;
}

class Piece {
  const Piece(this.text, {this.bold = false, this.code = false, this.link});

  final String text;
  final bool bold;
  final bool code;
  final String? link;
}

final _inline = RegExp(r'\*\*(.+?)\*\*' // bold
    r'|`([^`]+)`' // code
    r'|\[([^\]]+)\]\((https?://[^\s)]+)\)' // [name](link)
    r'|(https?://[^\s<>"]+[^\s<>".,;:!?)\]،؛؟])'); // plain link

List<Piece> parseInline(String text, {bool bold = false}) {
  final pieces = <Piece>[];
  var end = 0;
  for (final m in _inline.allMatches(text)) {
    if (m.start > end) pieces.add(Piece(text.substring(end, m.start), bold: bold));
    if (m[1] != null) {
      pieces.addAll(bold ? [Piece(m[1]!, bold: true)] : parseInline(m[1]!, bold: true));
    } else if (m[2] != null) {
      pieces.add(Piece(m[2]!, code: true, bold: bold));
    } else {
      pieces.add(Piece(m[3] ?? m[5]!, link: m[4] ?? m[5], bold: bold));
    }
    end = m.end;
  }
  if (end < text.length) pieces.add(Piece(text.substring(end), bold: bold));
  return pieces;
}

/// Shows an answer, each paragraph in its own direction.
class RichMessage extends StatefulWidget {
  const RichMessage(this.text, {super.key, required this.onLink});

  final String text;
  final void Function(String link) onLink;

  @override
  State<RichMessage> createState() => _RichMessageState();
}

class _RichMessageState extends State<RichMessage> {
  final _taps = <TapGestureRecognizer>[];

  void _clearTaps() {
    for (final t in _taps) {
      t.dispose();
    }
    _taps.clear();
  }

  @override
  void dispose() {
    _clearTaps();
    super.dispose();
  }

  TextSpan _span(Piece p) {
    TapGestureRecognizer? tap;
    if (p.link != null) {
      tap = TapGestureRecognizer()..onTap = () => widget.onLink(p.link!);
      _taps.add(tap);
    }
    return TextSpan(
      text: p.text,
      recognizer: tap,
      mouseCursor: p.link != null ? SystemMouseCursors.click : null,
      style: TextStyle(
        fontWeight: p.bold ? FontWeight.w600 : null,
        color: p.link != null ? Nine.sand : null,
        decoration: p.link != null ? TextDecoration.underline : null,
        decorationColor: Nine.sand,
        fontFamily: p.code ? 'Consolas' : null,
        backgroundColor: p.code ? Nine.panel : null,
      ),
    );
  }

  Widget _line(Block b, TextStyle style) => Text.rich(
        TextSpan(children: [for (final p in parseInline(b.text)) _span(p)]),
        style: style,
        textDirection: directionOf(b.text),
      );

  Widget _block(Block b) {
    const style = TextStyle(fontSize: 15, height: 1.6, color: Nine.text);
    switch (b.kind) {
      case BlockKind.code:
        return Container(
          width: double.infinity,
          padding: const EdgeInsets.all(12),
          decoration: BoxDecoration(
              color: Nine.panel, border: Border.all(color: Nine.line), borderRadius: BorderRadius.circular(8)),
          child: Text(b.text,
              textDirection: TextDirection.ltr,
              style: style.copyWith(fontFamily: 'Consolas', fontSize: 13.5, height: 1.45)),
        );
      case BlockKind.bullet:
        return Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          textDirection: directionOf(b.text),
          children: [
            SizedBox(width: 24, child: Text(b.marker, textAlign: TextAlign.center, style: style.copyWith(color: Nine.sand))),
            Expanded(child: _line(b, style)),
          ],
        );
      case BlockKind.heading:
        return SizedBox(width: double.infinity, child: _line(b, style.copyWith(fontSize: 16.5, fontWeight: FontWeight.w600)));
      case BlockKind.text || BlockKind.note:
        return SizedBox(width: double.infinity, child: _line(b, style));
    }
  }

  @override
  Widget build(BuildContext context) {
    _clearTaps();
    final blocks = parseBlocks(widget.text);
    final notes = [for (final b in blocks) if (b.kind == BlockKind.note) b];
    final rest = [for (final b in blocks) if (b.kind != BlockKind.note) b];
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        for (final b in rest) Padding(padding: const EdgeInsets.only(bottom: 6), child: _block(b)),
        if (notes.isNotEmpty)
          Container(
            margin: const EdgeInsets.only(top: 6),
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
            decoration: BoxDecoration(
              color: Nine.panel,
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: Nine.line),
            ),
            child: Column(children: [
              for (final b in notes)
                SizedBox(
                  width: double.infinity,
                  child: _line(b, const TextStyle(fontSize: 14, height: 1.6, color: Nine.text)),
                ),
            ]),
          ),
      ],
    );
  }
}
