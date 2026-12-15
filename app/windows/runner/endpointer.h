#ifndef RUNNER_ENDPOINTER_H_
#define RUNNER_ENDPOINTER_H_

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>

// Decides from the loudness of the microphone when someone starts and stops talking.
// Audio is 16 kHz, 16 bit, mono.
class Endpointer {
 public:
  enum class State { kWaiting, kTalking, kDone, kNothing };

  static constexpr int kRate = 16000;
  static constexpr int kFrame = kRate / 50;  // 20 ms

  // |skip_ms|: at the start, don't take sound for speech (9S's own beep).
  // |voice|: how loud the speaker was just before, if known. Much quieter sound isn't them.
  explicit Endpointer(int skip_ms = 0, double voice = 0) : skip_(skip_ms / 20), known_(voice), voice_(voice) {}

  // The loudest 20 ms, to pass as |voice|.
  static double Loudest(const int16_t* samples, size_t count) {
    double loudest = 0;
    for (size_t i = 0; i + kFrame <= count; i += kFrame) {
      double sum = 0;
      for (int k = 0; k < kFrame; ++k) sum += static_cast<double>(samples[i + k]) * samples[i + k];
      loudest = std::max(loudest, std::sqrt(sum / kFrame));
    }
    return loudest;
  }

  State Feed(const int16_t* samples, size_t count) {
    for (size_t i = 0; i < count; ++i) {
      sum_ += static_cast<double>(samples[i]) * samples[i];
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
  static constexpr int kWaitFrames = 350;     // 7 s without a word
  static constexpr int kShortestFrames = 2;   // more would miss "no" and "لا"
  static constexpr int kMaxFrames = 1500;     // 30 s at most

  void Frame(double loudness) {
    loudness_ = loudness;
    ++frames_;
    if (state_ == State::kDone || state_ == State::kNothing) return;
    if (frames_ <= skip_) return;
    if (noise_ < 0) noise_ = std::min(loudness, 600.0);
    if (state_ == State::kWaiting) {
      const bool loud = loudness > std::max({noise_ * 2.5, known_ * 0.25, 220.0});
      // The background level follows the room: quickly down, slowly up.
      noise_ += (loudness - noise_) * (loudness < noise_ ? 0.06 : 0.015);
      score_ = std::max(0, score_ + (loud ? 1 : -1));
      voice_ = std::max(voice_ * 0.99, loudness);
      if (score_ >= 6) state_ = State::kTalking;
      if (frames_ - skip_ >= kWaitFrames) state_ = State::kNothing;
      return;
    }
    // Rooms are rarely silent, so the end is when it gets much quieter than the voice was. Short
    // noises afterwards only delay it a little.
    voice_ = std::max(voice_ * 0.998, loudness);  // half after 7 s
    const bool loud = loudness > std::max({voice_ * 0.3, noise_ * 1.5, 220.0});
    quiet_ = loud ? std::max(0, quiet_ - 8) : quiet_ + 1;
    talked_ += loud ? 1 : 0;
    if (frames_ >= kMaxFrames) {
      state_ = State::kDone;
    } else if (quiet_ >= kSilenceFrames) {
      if (talked_ >= kShortestFrames) {
        state_ = State::kDone;
      } else {  // a click or a knock, shorter than any word: keep waiting
        state_ = State::kWaiting;
        score_ = quiet_ = talked_ = 0;
        voice_ = known_;
      }
    }
  }

  State state_ = State::kWaiting;
  int skip_;
  double known_;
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
