#ifndef RUNNER_ENDPOINTER_H_
#define RUNNER_ENDPOINTER_H_

#include <algorithm>
#include <array>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <vector>

// Decides from the loudness of the microphone when someone starts and stops talking.
// Audio is 16 kHz, 16 bit, mono.
class Endpointer {
 public:
  enum class State { kWaiting, kTalking, kDone, kNothing };

  static constexpr int kRate = 16000;
  static constexpr int kFrame = kRate / 50;  // 20 ms

  // |skip_ms|: at the start, don't take sound for speech (9S's own beep).
  // |voice|: how loud the speaker was just before, if known. Much quieter sound isn't them.
  // |wait_s|: how long to wait for the first word.
  explicit Endpointer(int skip_ms = 0, double voice = 0, int wait_s = 7)
      : skip_(skip_ms / 20), known_(voice), wait_(wait_s * 50), voice_(voice) {}

  // The loudest 20 ms, to pass as |voice|.
  static double Loudest(const int16_t* samples, size_t count) {
    double loudest = 0;
    NoRumble filter;
    for (size_t i = 0; i + kFrame <= count; i += kFrame) {
      double sum = 0;
      for (int k = 0; k < kFrame; ++k) {
        const double sound = filter.Next(samples[i + k]);
        sum += sound * sound;
      }
      loudest = std::max(loudest, std::sqrt(sum / kFrame));
    }
    return loudest;
  }

  // How loud the talking was: most of it is quieter than this, but a single knock doesn't change it.
  static double Typical(const int16_t* samples, size_t count) {
    std::vector<double> frames;
    NoRumble filter;
    for (size_t i = 0; i + kFrame <= count; i += kFrame) {
      double sum = 0;
      for (int k = 0; k < kFrame; ++k) {
        const double sound = filter.Next(samples[i + k]);
        sum += sound * sound;
      }
      frames.push_back(std::sqrt(sum / kFrame));
    }
    if (frames.empty()) return 0;
    const auto at = frames.begin() + static_cast<std::ptrdiff_t>(frames.size() * 8 / 10);
    std::nth_element(frames.begin(), at, frames.end());
    return *at;
  }

  State Feed(const int16_t* samples, size_t count) {
    for (size_t i = 0; i < count; ++i) {
      const double sound = filter_.Next(samples[i]);
      sum_ += sound * sound;
      if (++filled_ == kFrame) {
        Frame(std::sqrt(sum_ / kFrame));
        sum_ = 0;
        filled_ = 0;
      }
    }
    return state_;
  }

  State state() const { return state_; }

  // 0 to 1, for the moving bar on the screen.
  double level() const { return std::min(1.0, loudness_ / 4000.0); }

 private:
  static constexpr int kSilenceFrames = 55;   // 1.1 s of silence ends a message
  static constexpr int kShortestFrames = 2;   // more would miss "no" and "لا"
  static constexpr int kMaxFrames = 1500;     // 30 s of talking at most

  // Fans, engines and the mains hum are below 150 Hz, where voices have little.
  struct NoRumble {
    double x1 = 0, x2 = 0, y1 = 0, y2 = 0;
    double Next(double x) {  // a second order high-pass
      const double y = 0.95920 * (x - 2 * x1 + x2) + 1.91674 * y1 - 0.92007 * y2;
      x2 = x1;
      x1 = x;
      y2 = y1;
      y1 = y;
      return y;
    }
  };

  // The room's loudness while someone talks: what is left in the short pauses between words.
  double Floor() {
    double energy = 0;
    past_[static_cast<size_t>(at_++ % kPast)] = loudness_;
    for (int i = 1; i <= std::min(at_, 5); ++i) {
      const double one = past_[static_cast<size_t>((at_ - i) % kPast)];
      energy += one * one / 5;
    }
    calm_[static_cast<size_t>((at_ - 1) % kPast)] = std::sqrt(energy);
    if (at_ < 25) return 0;
    double floor = 1e9;
    for (int i = 0; i < std::min(at_, kPast); ++i) floor = std::min(floor, calm_[static_cast<size_t>(i)]);
    return floor;
  }

  void Frame(double loudness) {
    loudness_ = loudness;
    ++frames_;
    if (state_ == State::kDone || state_ == State::kNothing) return;
    if (frames_ <= skip_) return;
    // Someone may be talking already. Hardly ever if it goes on listening after its own answer.
    if (noise_ < 0) noise_ = std::min(loudness, wait_ > 350 ? 3000.0 : 600.0);
    if (state_ == State::kWaiting) {
      const bool loud = loudness > std::max({noise_ * 2.2, known_ * 0.25, 220.0});
      // The background level follows the room: quickly down, slowly up.
      noise_ += (loudness - noise_) * (loudness < noise_ ? 0.06 : 0.015);
      score_ = std::max(0, score_ + (loud ? 1 : -1));
      voice_ = std::max(voice_ * 0.99, loudness);
      if (score_ >= 6) state_ = State::kTalking;
      if (frames_ - skip_ >= wait_) state_ = State::kNothing;
      return;
    }
    // Rooms are rarely silent, so the end is when it gets much quieter than the voice was. Short
    // noises afterwards only delay it a little.
    voice_ = std::max(voice_ * 0.998, loudness);  // half after 7 s
    // Between the room's loudness and the voice's. The longer it takes, the more likely it is only noise.
    const double floor = Floor(), share = std::min(0.5, 0.28 + std::max(0, at_ - 100) * 0.0008);
    const bool loud = loudness > std::max({voice_ * 0.3, floor + (voice_ - floor) * share, noise_ * 1.5, 220.0});
    quiet_ = loud ? std::max(0, quiet_ - 8) : quiet_ + 1;
    talked_ += loud ? 1 : 0;
    if (at_ >= kMaxFrames) {  // counted from the first word, as it may have waited for minutes
      state_ = State::kDone;
    } else if (quiet_ >= kSilenceFrames) {
      if (talked_ >= kShortestFrames) {
        state_ = State::kDone;
      } else {  // a click or a knock, shorter than any word: keep waiting
        state_ = State::kWaiting;
        score_ = quiet_ = talked_ = at_ = 0;
        voice_ = known_;
      }
    }
  }

  State state_ = State::kWaiting;
  int skip_;
  double known_;
  int wait_;
  NoRumble filter_;
  static constexpr int kPast = 125;  // 2.5 s
  std::array<double, kPast> past_{}, calm_{};
  int at_ = 0;
  double sum_ = 0;
  int filled_ = 0;
  double noise_ = -1;  // loudness of the room
  double voice_;       // loudness of whoever talks
  double loudness_ = 0;
  int frames_ = 0;
  int score_ = 0;
  int quiet_ = 0;
  int talked_ = 0;
};

#endif  // RUNNER_ENDPOINTER_H_
