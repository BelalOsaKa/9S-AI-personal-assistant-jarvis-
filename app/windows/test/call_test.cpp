// From "9S" to the order, with the real code of voice.cpp but without a microphone or a sound from the speakers.
// Arguments: pairs of recordings without a header (16 kHz, 16 bit, mono), the name and then an order.
// For each pair: is the whole order recorded after "Yes, sir", also if it is much quieter than the call?
// Not part of the app. Build it with wake_word.cpp, core_implementations.cc and standard_codec.cc of
// flutter/ephemeral/cpp_client_wrapper, and flutter_windows.dll.lib.
#include <cstdio>
#include <deque>
#include <fstream>
#include <iterator>
#include <map>
#include <memory>
#include <optional>
#include <random>
#include <string>

#include <flutter/binary_messenger.h>
#include <flutter/standard_method_codec.h>
#define private public  // to hand it sound
#include "voice.cpp"
#undef private

namespace {

struct Messenger : flutter::BinaryMessenger {
  std::map<std::string, int> events;
  size_t heard_bytes = 0;
  void Send(const std::string&, const uint8_t* message, size_t size, flutter::BinaryReply) const override {
    auto* self = const_cast<Messenger*>(this);
    const auto call = flutter::StandardMethodCodec::GetInstance().DecodeMethodCall(message, size);
    ++self->events[call->method_name()];
    if (call->method_name() == "heard") self->heard_bytes = std::get<std::vector<uint8_t>>(*call->arguments()).size();
  }
  void SetMessageHandler(const std::string&, flutter::BinaryMessageHandler) override {}
};

std::vector<int16_t> Read(const char* name) {
  std::ifstream file(name, std::ios::binary);
  std::vector<char> bytes((std::istreambuf_iterator<char>(file)), {});
  const auto* data = reinterpret_cast<const int16_t*>(bytes.data());
  return {data, data + bytes.size() / 2};
}

}  // namespace

int main(int argc, char** argv) {
  ::CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
  HWND window = ::CreateWindowW(L"STATIC", L"", 0, 0, 0, 0, 0, HWND_MESSAGE, nullptr, nullptr, nullptr);
  int failed = 0;
  for (const double share : {1.0, 0.35, 0.18}) {
    int good = 0, all = 0;
    for (int i = 1; i + 1 < argc; i += 2) {
      Messenger messenger;
      Voice voice(window, &messenger);
      voice.greets_ = true;
      voice.greeting_.assign(Endpointer::kRate / 5, 0);  // silence, 0.2 s
      voice.greeting_wav_.assign(44 + voice.greeting_.size() * 2, 0);
      std::memcpy(voice.greeting_wav_.data(), "RIFF", 4);  // not playable, so nothing is heard
      const auto name = Read(argv[i]);
      auto order = Read(argv[i + 1]);
      for (auto& s : order) s = static_cast<int16_t>(s * share);
      std::mt19937 random(i);
      std::normal_distribution<double> hum(0, 20);
      voice.recent_.assign(Endpointer::kRate, 0);
      for (auto& s : voice.recent_) s = static_cast<int16_t>(hum(random));
      voice.recent_.insert(voice.recent_.end(), name.begin(), name.end());
      const DWORD ms = static_cast<DWORD>(name.size() / 16);
      voice.OnWake({0.9f, true, ::GetTickCount() - ms, ms, 0});
      std::vector<int16_t> room(Endpointer::kRate);  // one second until the order starts
      room.insert(room.end(), order.begin(), order.end());
      room.resize(room.size() + Endpointer::kRate * 9);
      for (auto& s : room) s = static_cast<int16_t>(std::clamp(s + hum(random), -32768.0, 32767.0));
      for (size_t at = 0; at + 800 <= room.size() && voice.listening_; at += 800) {
        WAVEHDR header{};
        header.lpData = reinterpret_cast<LPSTR>(&room[at]);
        header.dwBytesRecorded = 1600;
        voice.deaf_until_ = at < 12800 ? voice.deaf_until_ : 0;  // the recording is fed faster than real time
        voice.OnSound(&header);
      }
      ++all;
      const bool whole = messenger.heard_bytes / 2 >= name.size() / 2 + order.size();
      if (messenger.events["wake"] == 1 && messenger.events["greeted"] + messenger.events["heard"] == 2 && whole) ++good;
    }
    std::printf("order at %3.0f%% of the call's loudness: %d of %d recorded whole\n", share * 100, good, all);
    failed += all - good;
  }
  return failed ? 1 : 0;
}
