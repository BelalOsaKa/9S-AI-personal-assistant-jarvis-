#ifndef RUNNER_GREETING_H_
#define RUNNER_GREETING_H_

#include <windows.h>

#include <objbase.h>
#include <sapi.h>
#include <wrl/client.h>

#include <cstdint>
#include <cstdlib>
#include <vector>

// |text| in the voice |token| as sound (16 kHz, 16 bit, mono) without the silence around it, so it
// can be played at once and its length is known. Empty if Windows can't.
inline std::vector<int16_t> SayToMemory(const wchar_t* text, ISpObjectToken* token) {
  using Microsoft::WRL::ComPtr;
  WAVEFORMATEX format{WAVE_FORMAT_PCM, 1, 16000, 32000, 2, 16, 0};
  ComPtr<IStream> memory;
  ComPtr<ISpStream> stream;
  ComPtr<ISpVoice> voice;
  if (!token || FAILED(::CreateStreamOnHGlobal(nullptr, TRUE, &memory)) ||
      FAILED(::CoCreateInstance(CLSID_SpStream, nullptr, CLSCTX_ALL, IID_PPV_ARGS(&stream))) ||
      FAILED(stream->SetBaseStream(memory.Get(), SPDFID_WaveFormatEx, &format)) ||
      FAILED(::CoCreateInstance(CLSID_SpVoice, nullptr, CLSCTX_ALL, IID_PPV_ARGS(&voice))) ||
      FAILED(voice->SetVoice(token)) || FAILED(voice->SetOutput(stream.Get(), FALSE)) ||
      FAILED(voice->SetRate(2)) ||  // brisk: the user waits for it
      FAILED(voice->Speak(text, SPF_IS_NOT_XML, nullptr))) {
    return {};
  }
  STATSTG info{};
  if (FAILED(memory->Stat(&info, STATFLAG_NONAME))) return {};
  std::vector<int16_t> sound(static_cast<size_t>(info.cbSize.QuadPart / 2));
  ULONG read = 0;
  if (sound.empty() || FAILED(memory->Seek({}, STREAM_SEEK_SET, nullptr)) ||
      FAILED(memory->Read(sound.data(), static_cast<ULONG>(sound.size() * 2), &read))) {
    return {};
  }
  sound.resize(read / 2);
  const auto loud = [](int16_t sample) { return std::abs(static_cast<int>(sample)) > 150; };
  size_t from = 0, to = sound.size();
  while (from < to && !loud(sound[from])) ++from;
  while (to > from && !loud(sound[to - 1])) --to;
  return {sound.begin() + from, sound.begin() + to};
}

#endif  // RUNNER_GREETING_H_
