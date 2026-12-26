#ifndef RUNNER_VOICE_H_
#define RUNNER_VOICE_H_

#include <flutter/binary_messenger.h>
#include <flutter/encodable_value.h>
#include <flutter/method_channel.h>
#include <windows.h>

#include <mmsystem.h>
#include <sapi.h>
#include <wrl/client.h>

#include <deque>
#include <memory>
#include <optional>
#include <string>
#include <vector>

#include "endpointer.h"
#include "wake_word.h"

// The microphone, "9S", the keyboard shortcut and speaking. The Dart side is lib/voice.dart.
//
// The microphone is open only while 9S listens to you, or all the time if "9S" is turned on.
// In that case the last seconds are kept in memory, so "9S, what time is it?" works in one
// breath. Sound only leaves this class after the wake phrase or a press of the button.
//
// Everything runs on the window's thread: Windows sends window messages for sound and speech.
class Voice {
 public:
  Voice(HWND window, flutter::BinaryMessenger* messenger);
  ~Voice();

  std::optional<LRESULT> HandleMessage(UINT message, WPARAM wparam, LPARAM lparam);

 private:
  struct Part {
    std::wstring text;
    bool arabic;
  };

  void Send(const std::string& event, flutter::EncodableValue value = {});

  bool OpenMicrophone();
  void CloseMicrophone();
  void CloseMicrophoneIfUnused();
  void OnSound(WAVEHDR* buffer);

  bool SetWakeWord(bool on);
  bool StartWakeWord();
  void CheckMicrophone();
  void KeepWatch();
  void OnWake(const WakeWord::Heard& heard);

  bool Listen(bool greet);
  bool GoOn(int seconds);
  void Greet(double voice);
  void FindVoices();
  void CheckEnd();
  void Finish();
  void Cancel();

  void Speak(std::deque<Part> parts);
  void StopSpeaking();
  void SpeakNext();
  void OnSpeechEvents();

  // The natural voice: sound that arrives piece by piece, 24 kHz, 16 bit, mono.
  struct Piece {
    std::vector<uint8_t> sound;
    WAVEHDR header;
  };
  bool BeginSound(bool own_name);
  void AddSound(const std::vector<uint8_t>& sound);
  void EndSound();
  void CloseSound();
  void OnPlayed();

  HWND window_;
  std::unique_ptr<flutter::MethodChannel<flutter::EncodableValue>> channel_;
  bool shortcut_ = false;

  HWAVEIN microphone_ = nullptr;
  std::vector<std::vector<int16_t>> sounds_;
  std::vector<WAVEHDR> headers_;
  std::deque<int16_t> recent_;  // the last seconds, only while "9S" is on

  WakeWord wake_word_;
  // Sound can stop without an error: after sleep, or when a headset is unplugged. So it is checked
  // every few seconds, and everything is opened again if needed.
  bool wake_wanted_ = false;
  bool wake_reported_ = false;  // what the Dart side was told
  bool reopen_ = false;         // the laptop woke up
  bool sound_ = false;          // some came since the microphone was opened
  int checks_ = 0, failures_ = 0, silent_ = 0, wait_ = 0;
  ULONGLONG last_sound_ = 0;
  std::wstring microphone_name_;

  bool listening_ = false;
  std::vector<int16_t> recording_;
  Endpointer ears_;
  int buffers_ = 0;

  bool greets_ = true;             // says "Yes, sir" when called, otherwise it beeps
  std::vector<int16_t> greeting_;  // "Yes, sir"
  std::vector<uint8_t> greeting_wav_;
  std::vector<int16_t> own_greeting_;  // in the voice of Windows
  ULONGLONG deaf_until_ = 0;  // the time until which sound is ignored, while it says that
  size_t greet_in_ = 0;   // samples until it answers to its name, if no question follows
  ULONGLONG strict_until_ = 0;  // after a mistake: people are talking, so only a sure "9S" counts
  double caller_ = 0;     // how loud the name was
  bool open_ = false;     // the conversation goes on: nobody called it for this
  double talker_ = 0;     // how loud the last order was, so a TV further away isn't taken for the owner

  Microsoft::WRL::ComPtr<ISpVoice> voice_;
  Microsoft::WRL::ComPtr<ISpObjectToken> arabic_, english_;
  bool found_voices_ = false;
  bool lower_arabic_ = false;  // there is no male Arabic voice, so the female one is lowered
  std::deque<Part> to_say_;
  bool saying_own_name_ = false;  // then 9S must not wake itself
  HWAVEOUT speaker_ = nullptr;
  std::deque<std::unique_ptr<Piece>> pieces_;  // being played
  bool more_sound_ = false;
  ULONG saying_ = 0;  // number of the stream being spoken, 0 when silent
};

#endif  // RUNNER_VOICE_H_
