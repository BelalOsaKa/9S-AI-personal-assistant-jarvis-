// Tries the voice code on sound files, without the microphone. Not part of the app.
//   cl /std:c++17 /EHsc /utf-8 /DNOMINMAX /I..\runner voice_test.cpp ..\runner\wake_word.cpp sapi.lib ole32.lib user32.lib
//   voice_test file.wav...
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <algorithm>
#include <iterator>
#include <string>
#include <vector>

#include "endpointer.h"
#include "wake_word.h"

int wmain(int argc, wchar_t** argv) {
  ::CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
  HWND window = ::CreateWindowW(L"STATIC", L"", 0, 0, 0, 0, 0, HWND_MESSAGE, nullptr, nullptr, nullptr);
  for (int i = 1; i < argc; ++i) {
    std::wprintf(L"%-40ls", argv[i] + (wcslen(argv[i]) > 40 ? wcslen(argv[i]) - 40 : 0));

    WakeWord wake;
    if (!wake.Start(window, WM_APP, argv[i])) {
      std::wprintf(L" could not start\n");
      continue;
    }
    std::ifstream file(argv[i], std::ios::binary);
    std::vector<char> bytes((std::istreambuf_iterator<char>(file)), {});
    const auto* data = reinterpret_cast<const int16_t*>(bytes.data() + 44);
    const size_t total = (bytes.size() - 44) / 2;

    bool heard = false;
    const ULONGLONG end = ::GetTickCount64() + 4000;
    while (!heard && ::GetTickCount64() < end) {
      MSG message;
      while (::PeekMessageW(&message, nullptr, 0, 0, PM_REMOVE)) ::DispatchMessageW(&message);
      while (const auto found = wake.Next()) {
        const size_t from = std::min(total, static_cast<size_t>(found->start_seconds * 16000));
        const size_t length = std::min(total - from, static_cast<size_t>(found->length_ms) * 16);
        if (!found->sure && !WakeWord::CalledClearly(data, from, data + from, length)) {
          std::wprintf(L" unclear %.2f", found->confidence);
          continue;
        }
        heard = true;
        std::wprintf(L" WAKE%ls %.2f at %.2fs for %.2fs", found->sure ? L"" : L" (similar)", found->confidence,
                     found->start_seconds, found->length_ms / 1000.0);
      }
      ::Sleep(10);
    }
    if (!heard) std::wprintf(L" -");

    // The same sound through the part that notices when someone stops talking: first half a
    // second of noise, then the file, then eight seconds of noise, in rooms from quiet to loud.
    std::vector<int16_t> sound(8000);
    sound.insert(sound.end(), data, data + total);
    const size_t speech_end = sound.size();
    sound.resize(sound.size() + 8 * 16000);
    for (const double room : {35.0, 400.0, 900.0}) {
      std::vector<int16_t> mixed(sound);
      double loud = room;
      for (size_t k = 0; k < mixed.size(); ++k) {
        if (k % 3200 == 0) loud = room * (0.4 + 1.2 * std::rand() / RAND_MAX);  // changes 5 times a second
        const double noise = loud * 1.73 * (2.0 * std::rand() / RAND_MAX - 1);
        mixed[k] = static_cast<int16_t>(std::max(-32768.0, std::min(32767.0, mixed[k] + noise)));
      }
      Endpointer ears;
      size_t at = 0;
      while (at + 320 <= mixed.size() && ears.Feed(&mixed[at], 320) < Endpointer::State::kDone) at += 320;
      std::wprintf(L" | room %.0f: %ls %+.2fs", room,
                   ears.state() == Endpointer::State::kDone ? L"end" : L"NOTHING",
                   (static_cast<double>(at) - static_cast<double>(speech_end)) / 16000);
    }
    std::wprintf(L"\n");
  }
  ::DestroyWindow(window);
  return 0;
}
