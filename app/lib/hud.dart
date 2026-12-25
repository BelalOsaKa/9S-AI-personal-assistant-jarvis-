import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'theme.dart';

/// Small letters for labels, like on an instrument.
const hudText = TextStyle(fontFamily: 'Bahnschrift', fontFamilyFallback: Nine.arabicFonts, fontSize: 11, letterSpacing: 1.6, color: Nine.muted);

/// The thin frames behind every page. They don't move, so they cost nothing.
class HudBackdrop extends StatelessWidget {
  const HudBackdrop({super.key});

  @override
  Widget build(BuildContext context) =>
      const IgnorePointer(child: RepaintBoundary(child: CustomPaint(size: Size.infinite, painter: _FramePainter())));
}

class _FramePainter extends CustomPainter {
  const _FramePainter();

  @override
  void paint(Canvas canvas, Size size) {
    if (size.width < 300 || size.height < 300) return;
    final thin = Paint()
      ..color = Nine.sand.withValues(alpha: .20)
      ..strokeWidth = 1
      ..style = PaintingStyle.stroke;
    final faint = Paint()
      ..color = Nine.sand.withValues(alpha: .10)
      ..strokeWidth = 1
      ..style = PaintingStyle.stroke;
    final w = size.width, h = size.height;
    // A bar at the top left that fades out, with a brighter end.
    void bar(Offset at, double length, {bool left = false}) {
      final area = Rect.fromLTWH(left ? at.dx - length : at.dx, at.dy, length, 5);
      canvas.drawRect(
          area,
          Paint()
            ..shader = LinearGradient(colors: [
              Nine.sand.withValues(alpha: left ? 0 : .38),
              Nine.sand.withValues(alpha: left ? .38 : 0),
            ]).createShader(area));
      canvas.drawLine(Offset(area.left, at.dy + 8), Offset(area.right, at.dy + 8), faint);
      canvas.drawRect(Rect.fromLTWH(left ? at.dx - 26 : at.dx, at.dy + 7, 26, 2), Paint()..color = Nine.sand.withValues(alpha: .55));
    }

    bar(const Offset(16, 10), math.min(260, w * .3));
    bar(Offset(w - 16, h - 16), math.min(300, w * .34), left: true);
    // Corners.
    const c = 34.0, m = 16.0;
    canvas
      ..drawPath(Path()..moveTo(w - m - c * 2, 14)..lineTo(w - m, 14)..lineTo(w - m, 14 + c), thin)
      ..drawPath(Path()..moveTo(m, h - 12 - c)..lineTo(m, h - 12)..lineTo(m + c * 2, h - 12), thin)
      ..drawLine(Offset(w - m, h * .30), Offset(w - m, h * .62), faint)
      ..drawLine(Offset(w - m - 5, h * .34), Offset(w - m - 5, h * .46), thin);
    // A ruler on the right edge.
    for (var i = 0; i < 24; i++) {
      final y = h * .30 + (h * .32) * i / 23;
      canvas.drawLine(Offset(w - m, y), Offset(w - m + (i % 4 == 0 ? 8 : 4), y), i % 4 == 0 ? thin : faint);
    }
  }

  @override
  bool shouldRepaint(_FramePainter old) => false;
}

/// The time and date, like the corner of a cockpit.
class HudClock extends StatefulWidget {
  const HudClock({super.key, this.moving = true});

  final bool moving;

  @override
  State<HudClock> createState() => _HudClockState();
}

class _HudClockState extends State<HudClock> {
  Timer? _timer;

  static const _days = ['MONDAY', 'TUESDAY', 'WEDNESDAY', 'THURSDAY', 'FRIDAY', 'SATURDAY', 'SUNDAY'];

  @override
  void initState() {
    super.initState();
    if (widget.moving) _timer = Timer.periodic(const Duration(seconds: 5), (_) => setState(() {}));
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final t = DateTime.now();
    String two(int n) => '$n'.padLeft(2, '0');
    return IgnorePointer(
      child: Column(crossAxisAlignment: CrossAxisAlignment.end, mainAxisSize: MainAxisSize.min, children: [
        Text('${two(t.hour)}:${two(t.minute)}', style: hudText.copyWith(fontSize: 26, letterSpacing: 2, color: Nine.sand)),
        Text('${_days[t.weekday - 1]}  ${t.year}-${two(t.month)}-${two(t.day)}', style: hudText.copyWith(fontSize: 10)),
      ]),
    );
  }
}

/// A box with cut corners.
class CutCorners extends OutlinedBorder {
  const CutCorners({super.side, this.cut = 9});

  final double cut;

  Path _path(Rect r) => Path()
    ..moveTo(r.left + cut, r.top)
    ..lineTo(r.right, r.top)
    ..lineTo(r.right, r.bottom - cut)
    ..lineTo(r.right - cut, r.bottom)
    ..lineTo(r.left, r.bottom)
    ..lineTo(r.left, r.top + cut)
    ..close();

  @override
  Path getInnerPath(Rect rect, {TextDirection? textDirection}) => _path(rect.deflate(side.width));

  @override
  Path getOuterPath(Rect rect, {TextDirection? textDirection}) => _path(rect);

  @override
  void paint(Canvas canvas, Rect rect, {TextDirection? textDirection}) {
    if (side.style == BorderStyle.none) return;
    canvas.drawPath(_path(rect.deflate(side.width / 2)), side.toPaint());
  }

  @override
  CutCorners copyWith({BorderSide? side}) => CutCorners(side: side ?? this.side, cut: cut);

  @override
  CutCorners scale(double t) => CutCorners(side: side.scale(t), cut: cut * t);
}
