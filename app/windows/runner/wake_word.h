#ifndef RUNNER_WAKE_WORD_H_
#define RUNNER_WAKE_WORD_H_

#include <windows.h>

#include <sapi.h>
#include <wrl/client.h>

#include <optional>

// Listens for "9S" with the recogniser that is part of Windows. Everything happens on this
// computer: no sound is saved or sent anywhere.
class WakeWord {
 public:
  struct Heard {
    float confidence;
    DWORD start_tick;  // when the phrase began, as GetTickCount
    DWORD length_ms;
    double start_seconds;  // from the beginning of the sound, for tests
  };

  // |message| is posted to |window| when there may be something for Next(). |wav| replaces the
  // microphone in tests. Returns false if Windows has no English recogniser or no microphone.
  bool Start(HWND window, UINT message, const wchar_t* wav = nullptr);
  void Stop();
  bool running() const { return grammar_ != nullptr; }

  // The next time "9S" was heard, if any.
  std::optional<Heard> Next();

 private:
  Microsoft::WRL::ComPtr<ISpRecognizer> recognizer_;
  Microsoft::WRL::ComPtr<ISpRecoContext> context_;
  Microsoft::WRL::ComPtr<ISpRecoGrammar> grammar_;
};

#endif  // RUNNER_WAKE_WORD_H_
