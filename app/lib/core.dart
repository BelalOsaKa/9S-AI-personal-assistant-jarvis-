import 'dart:async';
import 'dart:math' as math;
import 'dart:typed_data';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';

import 'store.dart';
import 'voice.dart';

/// What the core shows.
enum CoreMood { starting, offline, idle, listening, thinking, speaking, asking }

CoreMood coreMoodOf(NinesStore store, Talk talk) => switch (talk.state) {
      TalkState.listening => CoreMood.listening,
      TalkState.speaking => CoreMood.speaking,
      TalkState.understanding || TalkState.answering => CoreMood.thinking,
      TalkState.quiet when store.thinking => CoreMood.thinking,
      TalkState.quiet when store.link == Link.connecting || store.link == Link.waking => CoreMood.starting,
      TalkState.quiet when store.link != Link.online => CoreMood.offline,
      TalkState.quiet when store.asksForYes => CoreMood.asking,
      _ => CoreMood.idle,
    };

/// How the core looks in one mood. It glides from one to the next.
class CoreLook {
  CoreLook(this.spin, this.heat, this.open, this.wild, this.whole);

  CoreLook.of(CoreMood mood)
      : this._(switch (mood) {
          CoreMood.starting => const [2.6, .75, .30, .8, .55],
          CoreMood.offline => const [.25, .30, .05, .1, .85],
          CoreMood.idle => const [1.0, .85, .0, .2, 1.0],
          CoreMood.listening => const [.7, 1.1, -.10, .3, 1.0],
          CoreMood.thinking => const [3.4, 1.15, .22, 1.0, 1.0],
          CoreMood.speaking => const [1.4, 1.2, .04, .5, 1.0],
          CoreMood.asking => const [.6, 1.0, .10, .3, 1.0],
        });

  CoreLook._(List<double> v) : this(v[0], v[1], v[2], v[3], v[4]);

  double spin; // how fast it turns
  double heat; // how bright it is
  double open; // how far the rings drift apart
  double wild; // how restless the middle is
  double whole; // how much of it is there

  void glide(CoreLook to, double share) {
    spin += (to.spin - spin) * share;
    heat += (to.heat - heat) * share;
    open += (to.open - open) * share;
    wild += (to.wild - wild) * share;
    whole += (to.whole - whole) * share;
  }
}

/// One part that turns as a whole.
class _Layer {
  const _Layer(this.tiltX, this.tiltZ, this.speed, {this.drift = 0, this.wave = 0, this.heat = 1});

  final double tiltX, tiltZ; // how its axis leans
  final double speed; // turns, in radians each second
  final double drift; // how far it moves when the core opens
  final double wave; // how strongly the voice moves it
  final double heat;
}

/// The glowing machine: thousands of short lines around a restless middle, in real 3D.
class CoreModel {
  CoreModel({int seed = 9}) : _random = math.Random(seed) {
    _build();
    final n = _lines.length ~/ _size;
    count = n;
    lines = Float32List.fromList(_lines);
    _lines.clear();
    positions = Float32List(n * 8);
    colors = Int32List(n * 4);
    texture = Float32List(n * 8);
    order = Uint16List(n * 6);
    for (var i = 0; i < n; i++) {
      texture.setAll(i * 8, const [0, 0, 0, _side, _side, _side, _side, 0]);
      final v = i * 4;
      order.setAll(i * 6, [v, v + 1, v + 2, v, v + 2, v + 3]);
    }
  }

  static const _side = 32.0; // of the glow picture
  static const _size = 11; // numbers for each line: layer, from xyz, to xyz, heat, width, phase, flicker

  static const layers = [
    _Layer(.10, .04, .10, drift: .10, wave: .5), // 0 the ring of debris
    _Layer(-.22, .10, -.17, drift: .20, wave: .8), // 1 the broken ring inside it
    _Layer(.10, .04, .10, drift: .16, wave: .3), // 2 its scaffolding, which turns with it
    _Layer(.45, -.20, .23, drift: -.06, wave: .6, heat: .75), // 3 a globe
    _Layer(1.15, .30, .55, drift: .30, wave: .9, heat: 1.2), // 4-6 three swinging hoops
    _Layer(-.90, .75, -.42, drift: .22, wave: .9, heat: 1.1),
    _Layer(.35, -1.05, .34, drift: .12, wave: .9),
    _Layer(.12, 0, -.05, drift: .05, wave: .4, heat: .8), // 7 streaks
    _Layer(.5, .3, 1.5, drift: .55, wave: 2.0, heat: 1.7), // 8 the middle
    _Layer(-.3, .5, .30, drift: .35, wave: 1.0), // 9 sparks
  ];

  final math.Random _random;
  final _lines = <double>[];
  late final int count;
  late final Float32List lines, positions, texture;
  late final Int32List colors;
  late final Uint16List order;

  final _turns = Float64List(layers.length);
  double _time = 0;
  final look = CoreLook.of(CoreMood.starting)..whole = 0;
  double level = 0; // of the voice, 0 to 1
  double yaw = 0, pitch = 0; // where it looks

  double _r(double from, double to) => from + _random.nextDouble() * (to - from);

  void _line(int layer, List<double> a, List<double> b, double heat, double width) => _lines.addAll([
        layer.toDouble(), ...a, ...b, heat, width, _r(0, math.pi * 2), _random.nextDouble() < .3 ? _r(2, 9) : _r(.2, 1.2), //
      ]);

  static List<double> _polar(double angle, double radius, double z) => [math.cos(angle) * radius, math.sin(angle) * radius, z];

  /// Uneven around the circle, so a ring looks worn and not drawn with a compass.
  static double _lumps(double a, double phase) =>
      .5 + .25 * math.sin(a * 3 + phase) + .15 * math.sin(a * 7 - phase * 2) + .10 * math.sin(a * 13 + phase * 3);

  void _build() {
    // The debris: short pieces along the ring, some across it.
    for (var i = 0; i < 3000; i++) {
      final a = _r(0, math.pi * 2), lumps = _lumps(a, 1.3);
      if (_random.nextDouble() > .25 + lumps) continue;
      final r = .93 + .05 * math.sin(a * 5) * .4 + _r(-.075, .075) * (.4 + lumps), z = _r(-.13, .13);
      final across = _random.nextDouble() < .22;
      final length = across ? 0.0 : _r(.004, .035);
      _line(0, _polar(a, r, z), _polar(a + length, across ? r + _r(.010, .045) : r + _r(-.006, .006), z),
          math.pow(_random.nextDouble(), 1.9) * .95 + .14, _r(.6, 1.35));
    }
    // Fire around it: wide, faint pieces that melt together where the ring is dense.
    for (var i = 0; i < 260; i++) {
      final a = _r(0, math.pi * 2), lumps = _lumps(a, 1.3);
      if (_random.nextDouble() > lumps + .1) continue;
      final r = .93 + _r(-.05, .05);
      _line(0, _polar(a, r, 0), _polar(a + _r(.03, .10), r, 0), .05 + .09 * lumps, _r(7, 13));
    }
    for (var i = 0; i < 90; i++) {
      final a = _r(0, math.pi * 2);
      if (_lumps(a, 4.1) > .45) _line(1, _polar(a, .77, 0), _polar(a + .07, .77, 0), .07, _r(5, 9));
    }
    // The broken ring: a wandering line, twice, with crumbs around it.
    for (var turn = 0; turn < 2; turn++) {
      var before = <double>[];
      for (var i = 0; i <= 220; i++) {
        final a = i / 220 * math.pi * 2;
        final r = .765 + turn * .018 + .016 * math.sin(a * 11 + turn) + _r(-.007, .007);
        final here = _polar(a, r, .03 * math.sin(a * 4 + turn));
        if (before.isNotEmpty && _lumps(a, 4.1 + turn) > .34) _line(1, before, here, _r(.35, .95), 1.1);
        before = here;
      }
    }
    for (var i = 0; i < 420; i++) {
      final a = _r(0, math.pi * 2), r = _r(.69, .84), z = _r(-.08, .08);
      if (_random.nextDouble() > _lumps(a, .4) + .15) continue;
      _line(1, _polar(a, r, z), _polar(a + _r(.006, .035), r, z), _r(.1, .7), _r(.6, 1.2));
    }
    // The scaffolding: long ribs with rungs, only on part of the ring.
    for (final (start, ribs) in const [(3.35, 10), (1.35, 5), (5.35, 4)]) {
      for (var i = 0; i < ribs; i++) {
        final a = start + i * .105, top = _r(1.05, 1.20), z = _r(-.05, .05);
        for (var part = 0; part < 7; part++) {
          final from = .90 + (top - .90) * part / 7;
          if (_random.nextDouble() < .86) {
            _line(2, _polar(a, from, z), _polar(a + _r(-.004, .004), from + (top - .90) / 8, z), _r(.25, .8), 1);
          }
        }
        for (final r in [1.0, 1.08, top]) {
          if (_random.nextDouble() < .7) _line(2, _polar(a, r, z), _polar(a + _r(.03, .105), r, z), _r(.25, .9), 1);
        }
      }
    }
    // The globe: broken circles around a ball.
    for (var ring = 1; ring < 12; ring++) {
      final up = -math.pi / 2 + math.pi * ring / 12, r = math.cos(up) * .60, z = math.sin(up) * .60;
      for (var i = 0; i < 64; i++) {
        final a = i / 64 * math.pi * 2;
        if (_lumps(a, ring * 1.7) + _r(-.3, .3) < .52) continue;
        _line(3, _polar(a, r, z), _polar(a + _r(.03, .09), r, z), _r(.08, .5), _r(.6, 1));
      }
    }
    // The hoops: many thin strands side by side that fade along the way.
    for (final (layer, radius) in const [(4, .47), (5, .55), (6, .39)]) {
      for (var strand = 0; strand < 12; strand++) {
        final r = radius + _r(-.030, .030), z = _r(-.045, .045), start = _r(0, 1.1), end = _r(3.0, 5.6);
        const parts = 46;
        for (var i = 0; i < parts; i++) {
          final a = start + (end - start) * i / parts, fade = math.sin(math.pi * i / parts);
          _line(layer, _polar(a, r, z), _polar(a + (end - start) / parts * 1.05, r, z), .05 + .40 * fade * fade, 1.1);
        }
      }
    }
    for (final (layer, radius) in const [(4, .47), (5, .55), (6, .39)]) {
      for (var i = 0; i < 22; i++) {
        final a = 1.4 + i * .12;
        _line(layer, _polar(a, radius, 0), _polar(a + .14, radius, 0), .10 * math.sin(math.pi * i / 22), 9);
      }
    }
    // Level streaks, denser near the middle.
    for (var i = 0; i < 900; i++) {
      final y = _r(-1, 1), x = _r(-1, 1), z = _r(-.3, .3);
      final r = math.sqrt(x * x + y * y);
      if (r > .95 || _random.nextDouble() < r * .75) continue;
      final long = math.pow(_random.nextDouble(), 3) * .28 + .008;
      _line(7, [x * .72, y * .55, z], [x * .72 + long, y * .55, z], (math.pow(_random.nextDouble(), 1.5) * .7 + .08) * (1.15 - r * .7), _r(.6, 1.2));
    }
    // The middle: threads wound around each other.
    for (var thread = 0; thread < 12; thread++) {
      final fx = 2 + _random.nextInt(4), fy = 3 + _random.nextInt(3), p = _r(0, 6), size = _r(.035, .135);
      var before = <double>[];
      for (var i = 0; i <= 90; i++) {
        final t = i / 90 * math.pi * 2;
        final here = [
          size * math.sin(fx * t + p) * (1 + .2 * math.sin(5 * t)), //
          size * math.cos(fy * t) * 1.05,
          size * math.sin((fx + 1) * t + p * 2),
        ];
        if (before.isNotEmpty) _line(8, before, here, _r(.15, .75), 1);
        before = here;
      }
    }
    // Sparks everywhere.
    for (var i = 0; i < 620; i++) {
      final up = math.asin(_r(-1, 1)), a = _r(0, math.pi * 2), r = .22 + math.pow(_random.nextDouble(), .7) * .85;
      final flat = math.cos(up) * r, z = math.sin(up) * r * .75;
      _line(9, _polar(a, flat, z), _polar(a + _r(.004, .03), flat, z), math.pow(_random.nextDouble(), 2) * .9 + .06, _r(.6, 1.4));
    }
  }

  /// Moves everything on by [dt] seconds.
  void step(double dt, CoreMood mood, double loudness) {
    _time += dt;
    look.glide(CoreLook.of(mood), 1 - math.exp(-dt * (mood == CoreMood.starting ? .9 : 2.8)));
    // How loud its own voice is isn't known here, so while it speaks this is the rhythm of speech.
    final wanted = switch (mood) {
      CoreMood.listening => loudness,
      CoreMood.speaking =>
        (.45 + .35 * math.sin(_time * 11) * math.sin(_time * 3.1) + .25 * math.sin(_time * 17 + 1)).clamp(0.0, 1.0),
      CoreMood.asking => .25 + .25 * math.sin(_time * 3),
      _ => 0.0,
    };
    level += (wanted - level) * (1 - math.exp(-dt * 14));
    for (var i = 0; i < layers.length; i++) {
      _turns[i] += layers[i].speed * look.spin * dt;
    }
  }

  /// Works out where every line is on a screen where the core has this [radius] around [cx], [cy].
  void project(double cx, double cy, double radius, double light) {
    final m = Float64List(9);
    final breath = 1 + .012 * math.sin(_time * .9);
    final cosY = math.cos(yaw), sinY = math.sin(yaw), cosP = math.cos(pitch), sinP = math.sin(pitch);
    var layer = -1;
    var scale = 1.0, hot = 1.0, own = 0.0;
    final width = math.max(1.0, radius / 260);
    light *= (.45 + radius / 260).clamp(0.0, 1.0); // small, the lines lie closer together and add up
    for (var i = 0; i < count; i++) {
      final at = i * _size;
      final l = lines[at].toInt();
      if (l != layer) {
        layer = l;
        final part = layers[l];
        final wobble = l == 8 ? look.wild * .4 : 0.0;
        _matrix(m, _turns[l], part.tiltX + wobble * math.sin(_time * 1.7), part.tiltZ + wobble * math.cos(_time * 1.3), cosY, sinY, cosP, sinP);
        scale = breath * (1 + look.open * part.drift * 2 + level * part.wave * .11);
        hot = part.heat * look.heat * (1 + level * part.wave * .35) * light;
        own = l == 8 ? look.wild : 0;
      }
      final phase = lines[at + 9], flicker = lines[at + 10];
      // Pieces come and go one by one while it builds itself up.
      final there = (look.whole * 1.25 - phase / (math.pi * 2)) * 4;
      if (there <= 0) {
        _hide(i);
        continue;
      }
      var s = scale;
      if (there < 1) s *= 1 + (1 - there) * .6; // flying in from outside
      if (own > 0) s *= 1 + own * .16 * math.sin(_time * 6 + phase);
      if (l == 9) s *= 1 + .10 * math.sin(_time * .5 * flicker + phase);
      final x1 = lines[at + 1] * s, y1 = lines[at + 2] * s, z1 = lines[at + 3] * s;
      final x2 = lines[at + 4] * s, y2 = lines[at + 5] * s, z2 = lines[at + 6] * s;
      final d1 = 3.2 / (3.2 - (m[6] * x1 + m[7] * y1 + m[8] * z1)), d2 = 3.2 / (3.2 - (m[6] * x2 + m[7] * y2 + m[8] * z2));
      final ax = cx + (m[0] * x1 + m[1] * y1 + m[2] * z1) * d1 * radius, ay = cy + (m[3] * x1 + m[4] * y1 + m[5] * z1) * d1 * radius;
      final bx = cx + (m[0] * x2 + m[1] * y2 + m[2] * z2) * d2 * radius, by = cy + (m[3] * x2 + m[4] * y2 + m[5] * z2) * d2 * radius;

      final depth = d1 * d1 * d1; // nearer is brighter
      final blink = flicker > 1.5 ? .55 + .45 * math.sin(_time * flicker + phase) : .85 + .15 * math.sin(_time * flicker + phase);
      final heat = lines[at + 7] * hot * depth * blink * math.min(1, there);
      final color = _glow(heat);

      // A flat piece with a soft picture on it: bright along the line, fading to the sides and past the ends.
      var dx = bx - ax, dy = by - ay;
      final length = math.sqrt(dx * dx + dy * dy);
      if (length > .001) {
        dx /= length;
        dy /= length;
      } else {
        dx = 1;
        dy = 0;
      }
      final half = lines[at + 8] * width * d1 * (2.4 + heat * 1.5);
      final ex = dx * half * .8, ey = dy * half * .8, sx = -dy * half, sy = dx * half;
      final p = i * 8;
      positions[p] = ax - ex + sx;
      positions[p + 1] = ay - ey + sy;
      positions[p + 2] = ax - ex - sx;
      positions[p + 3] = ay - ey - sy;
      positions[p + 4] = bx + ex - sx;
      positions[p + 5] = by + ey - sy;
      positions[p + 6] = bx + ex + sx;
      positions[p + 7] = by + ey + sy;
      final c = i * 4;
      colors[c] = color;
      colors[c + 1] = color;
      colors[c + 2] = color;
      colors[c + 3] = color;
    }
  }

  void _hide(int i) {
    positions.fillRange(i * 8, i * 8 + 8, 0);
    colors.fillRange(i * 4, i * 4 + 4, 0);
  }

  /// Turn around its own axis, lean that axis, then look at it from [yaw] and [pitch].
  static void _matrix(Float64List m, double turn, double tiltX, double tiltZ, double cy, double sy, double cp, double sp) {
    final ct = math.cos(turn), st = math.sin(turn);
    final cx = math.cos(tiltX), sx = math.sin(tiltX), cz = math.cos(tiltZ), sz = math.sin(tiltZ);
    // lean = Rz(tiltZ) * Rx(tiltX), then * Rz(turn)
    final a = [cz, -sz * cx, sz * sx, sz, cz * cx, -cz * sx, 0.0, sx, cx];
    for (var row = 0; row < 3; row++) {
      final p = a[row * 3], q = a[row * 3 + 1];
      a[row * 3] = p * ct + q * st;
      a[row * 3 + 1] = q * ct - p * st;
    }
    for (var c = 0; c < 3; c++) {
      final x = a[c], y = a[3 + c], z = a[6 + c];
      final x2 = x * cy + z * sy, z2 = z * cy - x * sy;
      m[c] = x2;
      m[3 + c] = y * cp - z2 * sp;
      m[6 + c] = y * sp + z2 * cp;
    }
  }

  /// From dark ember through orange to yellow-white. They add up where lines cross.
  static int _glow(double heat) {
    final h = heat.clamp(0.0, 1.9);
    final r = math.min(255, 255 * math.min(1.0, h * 1.35)).toInt();
    final g = math.min(255, 255 * (h * .42 + math.max(0, h - .75) * .38)).toInt();
    final b = math.min(255, 255 * (h * .07 + math.max(0, h - 1.0) * .45)).toInt();
    return 0xFF000000 | r << 16 | g << 8 | b;
  }

  double get time => _time;
}

/// A soft white spot; the colour comes from each line.
ui.Image _softSpot() {
  const n = 32;
  final recorder = ui.PictureRecorder();
  final canvas = Canvas(recorder);
  for (var y = 0; y < n; y++) {
    for (var x = 0; x < n; x++) {
      final u = ((x + .5) / n * 2 - 1).abs(), v = ((y + .5) / n * 2 - 1).abs();
      final side = math.exp(-v * v * 60) + .20 * math.exp(-v * v * 6) * (1 - v); // a sharp line in a wide glow
      final ends = 1 - math.pow(u, 6).toDouble();
      canvas.drawRect(Rect.fromLTWH(x + .0, y + .0, 1, 1), Paint()..color = Color.fromRGBO(255, 255, 255, (side * ends).clamp(0.0, 1.0)));
    }
  }
  final picture = recorder.endRecording();
  final image = picture.toImageSync(n, n);
  picture.dispose();
  return image;
}

/// The core on the screen. It follows the mouse, turns when it is dragged and calls [onTap] when it is clicked.
class CoreView extends StatefulWidget {
  const CoreView(this.store, this.talk, {super.key, this.light = 1, this.moving = true, this.onTap});

  final NinesStore store;
  final Talk talk;
  final double light; // less when there is text on top of it
  final bool moving;
  final VoidCallback? onTap;

  @override
  State<CoreView> createState() => _CoreViewState();
}

class _CoreViewState extends State<CoreView> with WidgetsBindingObserver {
  final _model = CoreModel();
  final _frame = ValueNotifier(0);
  late final _spot = _softSpot();
  final _since = Stopwatch(); // the last picture
  Timer? _timer;
  AppLifecycleState _state = AppLifecycleState.resumed;
  bool _onPage = true;
  CoreMood? _shown;
  double _light = 1;
  Offset _mouse = Offset.zero; // -1 to 1
  double _yaw = 0, _pitch = 0, _push = 0; // turned by hand
  bool _held = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _light = widget.light;
    widget.store.addListener(_still);
    widget.talk.addListener(_still);
    _state = WidgetsBinding.instance.lifecycleState ?? AppLifecycleState.resumed;
    _still();
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _onPage = TickerMode.of(context); // off while another page is open
    _plan();
  }

  /// Without movement it only changes when 9S starts to do something else.
  void _still() {
    if (widget.moving) return;
    final mood = coreMoodOf(widget.store, widget.talk);
    if (mood == _shown) return;
    _shown = mood;
    _model.step(30, mood, 0);
    _frame.value++;
  }

  @override
  void didUpdateWidget(CoreView old) {
    super.didUpdateWidget(old);
    if (widget.moving != old.moving) _plan();
    if (!widget.moving) {
      if (_light != widget.light) {
        _light = widget.light;
        _frame.value++;
      }
      _still();
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _state = state;
    _plan();
  }

  /// A timer and not a ticker: a ticker makes the whole window draw as often as the screen can, 144 times a second here.
  void _plan() {
    _timer?.cancel();
    _timer = null;
    if (!widget.moving || !_onPage || _state == AppLifecycleState.hidden || _state == AppLifecycleState.paused) {
      _since.stop();
      return;
    }
    final mood = coreMoodOf(widget.store, widget.talk);
    // Easy on the laptop: slower while nothing happens, and much slower while another window is in front.
    final wait = _state == AppLifecycleState.inactive ? 66 : mood == CoreMood.idle || mood == CoreMood.offline ? 25 : 16;
    _timer = Timer(Duration(milliseconds: wait), () {
      _tick(math.max(_since.elapsedMicroseconds / 1e6, wait / 1000));
      _plan();
    });
  }

  void _tick(double dt) {
    _since
      ..reset()
      ..start();
    final step = math.min(dt, .1);
    _model.step(step, coreMoodOf(widget.store, widget.talk), widget.talk.level);
    _light += (widget.light - _light) * (1 - math.exp(-step * 4));
    if (!_held) {
      _yaw += _push * step;
      _push *= math.exp(-step * 1.6);
      _pitch *= math.exp(-step * .5);
    }
    final share = 1 - math.exp(-step * 5), sway = _model.time;
    _model
      ..yaw += (_yaw + _mouse.dx * .45 + .38 * math.sin(sway * .23) - _model.yaw) * share
      ..pitch += (_pitch - _mouse.dy * .35 + .24 * math.sin(sway * .31) - _model.pitch) * share;
    _frame.value++;
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    widget.store.removeListener(_still);
    widget.talk.removeListener(_still);
    _timer?.cancel();
    _frame.dispose();
    _spot.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => Semantics(
        button: widget.onTap != null,
        label: 'Talk to 9S',
        child: MouseRegion(
          cursor: widget.onTap == null ? MouseCursor.defer : SystemMouseCursors.click,
          onHover: (e) {
            final size = context.size ?? const Size(1, 1);
            _mouse = Offset(e.localPosition.dx / size.width * 2 - 1, e.localPosition.dy / size.height * 2 - 1);
          },
          onExit: (_) => _mouse = Offset.zero,
          child: GestureDetector(
            behavior: HitTestBehavior.opaque,
            onTap: widget.onTap,
            onPanStart: (_) => _held = true,
            onPanUpdate: (d) {
              _yaw += d.delta.dx * .008;
              _pitch = (_pitch - d.delta.dy * .008).clamp(-1.2, 1.2);
            },
            onPanEnd: (d) {
              _held = false;
              _push = (d.velocity.pixelsPerSecond.dx * .004).clamp(-6.0, 6.0);
            },
            onPanCancel: () => _held = false,
            child: RepaintBoundary(
              child: CustomPaint(size: Size.infinite, painter: _CorePainter(_model, _spot, () => _light, _frame)),
            ),
          ),
        ),
      );
}

class _CorePainter extends CustomPainter {
  _CorePainter(this.model, this.spot, this.light, Listenable frame) : super(repaint: frame);

  final CoreModel model;
  final ui.Image spot;
  final double Function() light;
  static final _still = Float64List.fromList([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]);

  @override
  void paint(Canvas canvas, Size size) {
    final center = size.center(Offset.zero), radius = size.shortestSide * .385, on = light();
    if (radius < 10) return;
    canvas.clipRect(Offset.zero & size);
    _behind(canvas, center, radius, on);
    model.project(center.dx, center.dy, radius, on);
    final vertices = ui.Vertices.raw(VertexMode.triangles, model.positions,
        textureCoordinates: model.texture, colors: model.colors, indices: model.order);
    canvas.drawVertices(
        vertices,
        BlendMode.modulate,
        Paint()
          ..blendMode = BlendMode.plus
          ..shader = ImageShader(spot, TileMode.clamp, TileMode.clamp, _still, filterQuality: FilterQuality.low));
    vertices.dispose();
  }

  /// The light of the middle, and the faint smoky discs behind everything.
  void _behind(Canvas canvas, Offset center, double radius, double on) {
    final look = model.look, t = model.time;
    void light(double r, Color color, double strength) {
      final area = Rect.fromCircle(center: center, radius: r);
      canvas.drawRect(
          area,
          Paint()
            ..blendMode = BlendMode.plus
            ..shader = RadialGradient(colors: [
              color.withValues(alpha: (strength * on).clamp(0.0, 1.0)),
              color.withValues(alpha: (strength * .35 * on).clamp(0.0, 1.0)),
              color.withValues(alpha: 0),
            ], stops: const [0, .35, 1]).createShader(area));
    }

    final beat = look.heat * look.whole * (1 + model.level * .7);
    light(radius * 1.35, const Color(0xFFFF6A00), .13 * beat);
    light(radius * (.55 + model.level * .12), const Color(0xFFFF8A10), .40 * beat);
    light(radius * .19, const Color(0xFFFFD070), .62 * beat);

    for (final (r, width, from, speed) in const [(1.13, .13, .6, .05), (1.20, .05, 3.6, -.07)]) {
      final area = Rect.fromCircle(center: center, radius: radius * r);
      canvas.save();
      canvas.translate(center.dx, center.dy);
      canvas.rotate(from + t * speed);
      canvas.translate(-center.dx, -center.dy);
      canvas.drawArc(
          area,
          0,
          2.3,
          false,
          Paint()
            ..style = PaintingStyle.stroke
            ..strokeWidth = radius * width
            ..blendMode = BlendMode.plus
            ..shader = SweepGradient(
              colors: [const Color(0x00C08050), Color.fromRGBO(190, 120, 70, .17 * on), const Color(0x00C08050)],
              stops: const [0, .2, .366],
            ).createShader(area));
      canvas.restore();
    }
  }

  @override
  bool shouldRepaint(_CorePainter old) => old.model != model || old.spot != spot;
}
