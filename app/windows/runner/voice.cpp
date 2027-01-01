#include "voice.h"

#include <flutter/standard_method_codec.h>
#include <mmddk.h>

#include <cmath>
#include <cstring>

#include "greeting.h"

using Microsoft::WRL::ComPtr;

namespace {

constexpr UINT kWakeMessage = WM_APP + 10;
constexpr UINT kSpeechMessage = WM_APP + 11;
constexpr int kShortcutId = 1;
constexpr UINT_PTR kWatchTimer = 9101;
constexpr UINT kWatchMs = 2000;
constexpr ULONGLONG kSilentMs = 4000;  // a buffer comes every 50 ms, so this is long

constexpr int kRate = Endpointer::kRate;
constexpr size_t kBufferSamples = kRate / 20;  // 50 ms
constexpr int kBuffers = 20;
constexpr size_t kRecentSamples = 12 * kRate;
constexpr int kBeepMs = 400;  // the beep and its echo
constexpr ULONGLONG kStrictMs = 120'000;
constexpr size_t kBefore = kRate * 4 / 5;  // kept from before the first word
constexpr int kEchoMs = 200;  // after "Yes, sir"
constexpr size_t kPause = kRate * 2 / 5;  // after "9S", when no question follows in the same breath

constexpr wchar_t kNewVoices[] = L"HKEY_LOCAL_MACHINE\\SOFTWARE\\Microsoft\\Speech_OneCore\\Voices";

std::wstring Wide(const std::string& text) {
  if (text.empty()) return L"";
  const int size = static_cast<int>(text.size());
  std::wstring out(::MultiByteToWideChar(CP_UTF8, 0, text.data(), size, nullptr, 0), L'\0');
  ::MultiByteToWideChar(CP_UTF8, 0, text.data(), size, out.data(), static_cast<int>(out.size()));
  return out;
}

std::vector<uint8_t> Wav(const std::vector<int16_t>& samples) {
  const uint32_t bytes = static_cast<uint32_t>(samples.size() * 2);
  std::vector<uint8_t> out(44 + bytes);
  const auto put = [&out](size_t at, uint32_t value, int size) {
    for (int i = 0; i < size; ++i) out[at + i] = static_cast<uint8_t>(value >> (8 * i));
  };
  std::memcpy(&out[0], "RIFF", 4);
  put(4, 36 + bytes, 4);
  std::memcpy(&out[8], "WAVEfmt ", 8);
  put(16, 16, 4);
  put(20, 1, 2);  // PCM
  put(22, 1, 2);  // mono
  put(24, kRate, 4);
  put(28, kRate * 2, 4);
  put(32, 2, 2);
  put(34, 16, 2);
  std::memcpy(&out[36], "data", 4);
  put(40, bytes, 4);
  if (bytes) std::memcpy(&out[44], samples.data(), bytes);
  return out;
}

// Two soft notes, rising: "I'm listening". Falling: "I stopped listening".
void Beep(bool listening = true) {
  const auto notes = [](double first, double second) {
    std::vector<int16_t> samples;
    for (const double note : {first, second}) {
      const int length = kRate / 11;
      for (int i = 0; i < length; ++i) {
        const double fade = std::sin(3.14159265 * i / length);
        samples.push_back(static_cast<int16_t>(5000 * fade * std::sin(2 * 3.14159265 * note * i / kRate)));
      }
    }
    return Wav(samples);
  };
  static const std::vector<uint8_t> up = notes(660, 880), down = notes(660, 440);
  const auto& sound = listening ? up : down;
  ::PlaySoundW(reinterpret_cast<LPCWSTR>(sound.data()), nullptr, SND_MEMORY | SND_ASYNC | SND_NODEFAULT);
}

// Wireless headphones play music in phone quality while their microphone is used, so another
// microphone is chosen if there is one. See also wake_word.cpp.
UINT ChooseMicrophone() {
  const auto wireless = [](UINT device) {
    WAVEINCAPSW caps{};
    return ::waveInGetDevCapsW(device, &caps, sizeof(caps)) == MMSYSERR_NOERROR &&
           (std::wcsncmp(caps.szPname, L"Headset (", 9) == 0 || std::wcsstr(caps.szPname, L"Hands-Free"));
  };
  DWORD standard = WAVE_MAPPER, flags = 0;
  ::waveInMessage(reinterpret_cast<HWAVEIN>(static_cast<UINT_PTR>(WAVE_MAPPER)), DRVM_MAPPER_PREFERRED_GET,
                  reinterpret_cast<DWORD_PTR>(&standard), reinterpret_cast<DWORD_PTR>(&flags));
  if (standard == WAVE_MAPPER || !wireless(standard)) return WAVE_MAPPER;
  for (UINT i = 0; i < ::waveInGetNumDevs(); ++i) {
    if (!wireless(i)) return i;
  }
  return WAVE_MAPPER;
}

std::wstring MicrophoneName() {
  UINT device = ChooseMicrophone();
  if (device == WAVE_MAPPER) {
    DWORD standard = WAVE_MAPPER, flags = 0;
    ::waveInMessage(reinterpret_cast<HWAVEIN>(static_cast<UINT_PTR>(WAVE_MAPPER)), DRVM_MAPPER_PREFERRED_GET,
                    reinterpret_cast<DWORD_PTR>(&standard), reinterpret_cast<DWORD_PTR>(&flags));
    device = standard;
  }
  WAVEINCAPSW caps{};
  if (device == WAVE_MAPPER || ::waveInGetDevCapsW(device, &caps, sizeof(caps)) != MMSYSERR_NOERROR) return L"";
  return caps.szPname;
}

// Makes a woman's voice sound closer to a man's.
std::wstring Lower(const std::wstring& text) {
  std::wstring out = L"<pitch absmiddle=\"-10\">";
  for (const wchar_t c : text) {
    if (c == L'&') out += L"&amp;";
    else if (c == L'<') out += L"&lt;";
    else if (c == L'>') out += L"&gt;";
    else out += c;
  }
  return out + L"</pitch>";
}

ComPtr<ISpObjectToken> FindVoice(const wchar_t* wanted) {
  // The newer list has the Egyptian voice, the older one is always there.
  for (const wchar_t* list : {kNewVoices, SPCAT_VOICES}) {
    ComPtr<ISpObjectTokenCategory> category;
    ComPtr<IEnumSpObjectTokens> found;
    ComPtr<ISpObjectToken> token;
    if (SUCCEEDED(::CoCreateInstance(CLSID_SpObjectTokenCategory, nullptr, CLSCTX_ALL, IID_PPV_ARGS(&category))) &&
        SUCCEEDED(category->SetId(list, FALSE)) &&
        SUCCEEDED(category->EnumTokens(wanted, nullptr, &found)) &&
        found->Next(1, &token, nullptr) == S_OK) {
      return token;
    }
  }
  return nullptr;
}

}  // namespace

Voice::Voice(HWND window, flutter::BinaryMessenger* messenger) : window_(window) {
  channel_ = std::make_unique<flutter::MethodChannel<flutter::EncodableValue>>(
      messenger, "nines/voice", &flutter::StandardMethodCodec::GetInstance());
  channel_->SetMethodCallHandler([this](const auto& call, auto result) {
    const std::string& name = call.method_name();
    const auto* args = call.arguments();
    if (name == "listen" && args && std::holds_alternative<bool>(*args)) {
      result->Success(flutter::EncodableValue(Listen(std::get<bool>(*args))));
    } else if (name == "goOn" && args && std::holds_alternative<int32_t>(*args)) {
      result->Success(flutter::EncodableValue(GoOn(std::get<int32_t>(*args))));
    } else if (name == "stopped") {
      Beep(false);
      result->Success();
    } else if (name == "setGreeting" && args && std::holds_alternative<bool>(*args)) {
      greets_ = std::get<bool>(*args);
      result->Success();
    } else if (name == "finish") {
      if (listening_ && (greet_in_ || ::GetTickCount64() < deaf_until_ ||
                         (open_ && ears_.state() == Endpointer::State::kWaiting))) {  // nothing was said yet
        Cancel();
        Send("nothing");
      } else if (listening_) {
        Finish();
      }
      result->Success();
    } else if (name == "misheard") {
      strict_until_ = ::GetTickCount64() + kStrictMs;
      result->Success();
    } else if (name == "cancel") {
      Cancel();
      result->Success();
    } else if (name == "setWakeWord" && args && std::holds_alternative<bool>(*args)) {
      result->Success(flutter::EncodableValue(SetWakeWord(std::get<bool>(*args))));
    } else if (name == "speak" && args && std::holds_alternative<flutter::EncodableList>(*args)) {
      std::deque<Part> parts;
      for (const auto& item : std::get<flutter::EncodableList>(*args)) {
        const auto* map = std::get_if<flutter::EncodableMap>(&item);
        if (!map) continue;
        const auto text = map->find(flutter::EncodableValue("text"));
        const auto arabic = map->find(flutter::EncodableValue("arabic"));
        if (text == map->end() || arabic == map->end()) continue;
        const auto* words = std::get_if<std::string>(&text->second);
        const auto* is_arabic = std::get_if<bool>(&arabic->second);
        if (words && is_arabic) parts.push_back({Wide(*words), *is_arabic});
      }
      Speak(std::move(parts));
      result->Success();
    } else if (name == "beginSound" && args && std::holds_alternative<bool>(*args)) {
      result->Success(flutter::EncodableValue(BeginSound(std::get<bool>(*args))));
    } else if (name == "addSound" && args && std::holds_alternative<std::vector<uint8_t>>(*args)) {
      AddSound(std::get<std::vector<uint8_t>>(*args));
      result->Success();
    } else if (name == "endSound") {
      EndSound();
      result->Success();
    } else if (name == "setGreetingSound" && args && std::holds_alternative<std::vector<uint8_t>>(*args)) {
      // 16 kHz, 16 bit, mono. Nothing: the voice of Windows.
      const auto& sound = std::get<std::vector<uint8_t>>(*args);
      if (::GetTickCount64() < deaf_until_) ::PlaySoundW(nullptr, nullptr, 0);  // it plays from this memory
      greeting_.assign(sound.size() / 2, 0);
      if (!greeting_.empty()) std::memcpy(greeting_.data(), sound.data(), greeting_.size() * 2);
      if (greeting_.empty()) greeting_ = own_greeting_;
      greeting_wav_ = greeting_.empty() ? std::vector<uint8_t>() : Wav(greeting_);
      result->Success();
    } else if (name == "stopSpeaking") {
      StopSpeaking();
      result->Success();
    } else if (name == "hasShortcut") {
      result->Success(flutter::EncodableValue(shortcut_));
    } else {
      result->NotImplemented();
    }
  });
  // Ctrl+Alt+9, from any program.
  shortcut_ = ::RegisterHotKey(window_, kShortcutId, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, '9') != FALSE;
  // Ready before it is needed, so the answer comes at once.
  FindVoices();
  greeting_ = own_greeting_ = SayToMemory(L"Yes sir.", english_.Get());
  if (!greeting_.empty()) greeting_wav_ = Wav(greeting_);
}

Voice::~Voice() {
  ::KillTimer(window_, kWatchTimer);
  if (shortcut_) ::UnregisterHotKey(window_, kShortcutId);
  wake_word_.Stop();
  CloseMicrophone();
  StopSpeaking();
  Cancel();  // the sound of the greeting must not outlive it
  if (voice_) voice_->SetNotifySink(nullptr);
}

void Voice::Send(const std::string& event, flutter::EncodableValue value) {
  channel_->InvokeMethod(event, std::make_unique<flutter::EncodableValue>(std::move(value)));
}

// ---- microphone ----

bool Voice::OpenMicrophone() {
  if (microphone_) return true;
  WAVEFORMATEX format{};
  format.wFormatTag = WAVE_FORMAT_PCM;
  format.nChannels = 1;
  format.nSamplesPerSec = kRate;
  format.wBitsPerSample = 16;
  format.nBlockAlign = 2;
  format.nAvgBytesPerSec = kRate * 2;
  if (::waveInOpen(&microphone_, ChooseMicrophone(), &format, reinterpret_cast<DWORD_PTR>(window_), 0,
                   CALLBACK_WINDOW) != MMSYSERR_NOERROR) {
    microphone_ = nullptr;
    return false;
  }
  sounds_.assign(kBuffers, std::vector<int16_t>(kBufferSamples));
  headers_.assign(kBuffers, WAVEHDR{});
  for (int i = 0; i < kBuffers; ++i) {
    headers_[i].lpData = reinterpret_cast<LPSTR>(sounds_[i].data());
    headers_[i].dwBufferLength = static_cast<DWORD>(kBufferSamples * 2);
    ::waveInPrepareHeader(microphone_, &headers_[i], sizeof(WAVEHDR));
    ::waveInAddBuffer(microphone_, &headers_[i], sizeof(WAVEHDR));
  }
  if (::waveInStart(microphone_) != MMSYSERR_NOERROR) {
    CloseMicrophone();
    return false;
  }
  last_sound_ = ::GetTickCount64();
  sound_ = false;
  microphone_name_ = MicrophoneName();
  KeepWatch();
  return true;
}

void Voice::CloseMicrophone() {
  if (!microphone_) return;
  const HWAVEIN closing = microphone_;
  microphone_ = nullptr;
  ::waveInReset(closing);
  for (auto& header : headers_) ::waveInUnprepareHeader(closing, &header, sizeof(WAVEHDR));
  ::waveInClose(closing);
  // Messages about these buffers may still wait, and the next microphone could get the same handle.
  MSG message;
  while (::PeekMessageW(&message, window_, MM_WIM_OPEN, MM_WIM_DATA, PM_REMOVE)) {
  }
  recent_.clear();
}

void Voice::CloseMicrophoneIfUnused() {
  if (!listening_ && !wake_word_.running()) CloseMicrophone();
}

void Voice::KeepWatch() {
  if (wake_wanted_ || microphone_) {
    ::SetTimer(window_, kWatchTimer, kWatchMs, nullptr);
  } else {
    ::KillTimer(window_, kWatchTimer);
  }
}

void Voice::CheckMicrophone() {
  while (const auto heard = wake_word_.Next()) OnWake(*heard);  // also notices that its sound ended
  bool lost = reopen_ || (microphone_ && ::GetTickCount64() - last_sound_ > kSilentMs);
  // Another microphone is the standard now, for example of a headset.
  if (!lost && microphone_ && !listening_ && ++checks_ % 5 == 0) {
    const std::wstring name = MicrophoneName();
    lost = !name.empty() && name != microphone_name_;
  }
  if (lost) {
    reopen_ = false;
    failures_ = 0;
    if (microphone_ && !sound_) ++silent_;
    wait_ = std::min(silent_, 14);
    wake_word_.Stop();
    if (listening_) {
      Cancel();
      Send("nothing");
    }
    CloseMicrophone();
  }
  if (wake_wanted_ && !listening_ && (!wake_word_.running() || wake_word_.ended())) {
    if (wait_ > 0) {
      --wait_;
    } else if (StartWakeWord()) {
      failures_ = 0;
    } else {
      ++failures_;
      wait_ = std::min(failures_, 14);  // at most every half minute
    }
  }
  if (wake_wanted_ && !listening_) {
    const bool on = wake_word_.running() && sound_;
    // Right after waking up it often needs a second try. That isn't worth a message.
    if (on != wake_reported_ && (on || failures_ >= 3 || silent_ >= 2)) {
      wake_reported_ = on;
      Send("wakeWord", flutter::EncodableValue(on));
    }
  }
  KeepWatch();
}

void Voice::OnSound(WAVEHDR* buffer) {
  const auto* samples = reinterpret_cast<const int16_t*>(buffer->lpData);
  const size_t count = buffer->dwBytesRecorded / 2;
  if (count) {
    last_sound_ = ::GetTickCount64();
    sound_ = true;
    silent_ = 0;
  }
  if (wake_word_.running()) {
    recent_.insert(recent_.end(), samples, samples + count);
    if (recent_.size() > kRecentSamples) {
      recent_.erase(recent_.begin(), recent_.begin() + (recent_.size() - kRecentSamples));
    }
  }
  if (listening_ && ::GetTickCount64() < deaf_until_) {
    // it hears itself
  } else if (listening_) {
    recording_.insert(recording_.end(), samples, samples + count);
    ears_.Feed(samples, count);
    // It may wait for minutes. That silence is neither kept nor sent.
    if (open_ && ears_.state() == Endpointer::State::kWaiting && recording_.size() > kBefore) {
      recording_.erase(recording_.begin(), recording_.end() - kBefore);
    }
    if (++buffers_ % 2 == 0) Send("level", flutter::EncodableValue(ears_.level()));
    if (greet_in_) {
      if (ears_.state() != Endpointer::State::kWaiting) {
        greet_in_ = 0;  // the question came already
      } else if (greet_in_ <= count) {
        // Not compared with the loudness of the call: people call loudly and go on quietly.
        Greet();
        Send("greeted");
      } else {
        greet_in_ -= count;
      }
    }
  }
  ::waveInAddBuffer(microphone_, buffer, sizeof(WAVEHDR));
  if (listening_) CheckEnd();  // may close the microphone, so it comes last
}

// ---- "9S" ----

bool Voice::SetWakeWord(bool on) {
  wake_wanted_ = on;
  failures_ = silent_ = wait_ = 0;
  if (on && !wake_word_.running()) {
    StartWakeWord();
  } else if (!on) {
    wake_word_.Stop();
    recent_.clear();
    CloseMicrophoneIfUnused();
  }
  KeepWatch();
  return wake_reported_ = wake_word_.running();
}

bool Voice::StartWakeWord() {
  const bool on = OpenMicrophone() && wake_word_.Start(window_, kWakeMessage);
  if (!on) wake_word_.Stop();
  CloseMicrophoneIfUnused();
  return on;
}

void Voice::OnWake(const WakeWord::Heard& heard) {
  if (listening_ || ((saying_ || speaker_) && (saying_own_name_ || !heard.sure))) return;
  if (!heard.sure && ::GetTickCount64() < strict_until_) return;
  // Start from the sound since the wake phrase: there may be a question in the same breath.
  const size_t since_start = static_cast<size_t>(::GetTickCount() - heard.start_tick) * (kRate / 1000);
  const size_t phrase = static_cast<size_t>(heard.length_ms) * (kRate / 1000);
  const size_t kept = std::min(since_start, recent_.size());
  const size_t after = since_start > phrase ? std::min(since_start - phrase, kept) : 0;
  if (!heard.sure) {
    const std::vector<int16_t> sound(recent_.begin(), recent_.end());
    const size_t before = sound.size() - kept;
    if (!WakeWord::CalledClearly(sound.data(), before, sound.data() + before, kept - after)) return;
  }
  StopSpeaking();
  recording_.assign(recent_.end() - kept, recent_.end());
  const double voice = Endpointer::Loudest(recording_.data(), kept - after);
  ears_ = Endpointer(0, voice / 4);  // the order may be much quieter than the call, but the echo of the call isn't one
  ears_.Feed(recording_.data() + (kept - after), after);
  if (ears_.state() == Endpointer::State::kWaiting) {
    greet_in_ = after < kPause ? kPause - after : 1;
  }
  listening_ = true;
  open_ = false;
  buffers_ = 0;
  Send("wake", flutter::EncodableValue(heard.sure));
  CheckEnd();
}

// ---- listening ----

// "Yes, sir", or a beep. What the microphone hears of it is left out of the recording.
void Voice::Greet() {
  greet_in_ = 0;
  if (greets_ && !greeting_wav_.empty() &&
      ::PlaySoundW(reinterpret_cast<LPCWSTR>(greeting_wav_.data()), nullptr, SND_MEMORY | SND_ASYNC | SND_NODEFAULT)) {
    deaf_until_ = ::GetTickCount64() + greeting_.size() * 1000 / kRate + kEchoMs;
    ears_ = Endpointer();
  } else {
    Beep();
    ears_ = Endpointer(kBeepMs);
  }
}

bool Voice::Listen(bool greet) {
  if (listening_) return true;
  StopSpeaking();
  if (!OpenMicrophone()) return false;
  recording_.clear();
  if (greet) {
    Greet();
  } else {
    Beep();
    ears_ = Endpointer(kBeepMs);
  }
  buffers_ = 0;
  listening_ = true;
  open_ = false;
  return true;
}

// Listen again after an answer, without a sound: the owner may have more to say.
bool Voice::GoOn(int seconds) {
  if (listening_) return true;
  StopSpeaking();
  if (!OpenMicrophone()) return false;
  recording_.clear();
  ears_ = Endpointer(kEchoMs, talker_, std::clamp(seconds, 7, 600));
  buffers_ = 0;
  listening_ = open_ = true;
  return true;
}

void Voice::CheckEnd() {
  if (ears_.state() == Endpointer::State::kDone) {
    Finish();
  } else if (ears_.state() == Endpointer::State::kNothing) {
    Cancel();
    Send("nothing");
  }
}

void Voice::Finish() {
  greet_in_ = 0;
  listening_ = open_ = false;
  talker_ = Endpointer::Typical(recording_.data(), recording_.size());
  Send("heard", flutter::EncodableValue(Wav(recording_)));
  recording_ = {};
  CloseMicrophoneIfUnused();
}

void Voice::Cancel() {
  if (::GetTickCount64() < deaf_until_) ::PlaySoundW(nullptr, nullptr, 0);
  deaf_until_ = 0;
  greet_in_ = 0;
  listening_ = open_ = false;
  recording_ = {};
  CloseMicrophoneIfUnused();
}

// ---- speaking ----

void Voice::FindVoices() {
  if (found_voices_) return;
  found_voices_ = true;
  // 9S is male. Windows' only male Arabic voice is the Saudi one, which has to be added in Windows.
  // Languages are compared as text, and Windows writes Egypt's as "0c01" but others without the zero.
  for (const wchar_t* wanted : {L"Language=401;Gender=Male", L"Language=0401;Gender=Male"}) {
    if (!arabic_) arabic_ = FindVoice(wanted);
  }
  lower_arabic_ = !arabic_;
  for (const wchar_t* wanted : {L"Language=0c01", L"Language=c01", L"Language=C01", L"Language=401", L"Language=0401"}) {
    if (!arabic_) arabic_ = FindVoice(wanted);
  }
  for (const wchar_t* wanted : {L"Language=409;Gender=Male", L"Language=409"}) {
    if (!english_) english_ = FindVoice(wanted);
  }
}

void Voice::Speak(std::deque<Part> parts) {
  StopSpeaking();
  if (!voice_) {
    if (FAILED(::CoCreateInstance(CLSID_SpVoice, nullptr, CLSCTX_ALL, IID_PPV_ARGS(&voice_)))) {
      Send("spoken");
      return;
    }
    voice_->SetInterest(SPFEI(SPEI_END_INPUT_STREAM), SPFEI(SPEI_END_INPUT_STREAM));
    voice_->SetNotifyWindowMessage(window_, kSpeechMessage, 0, 0);
    FindVoices();
  }
  to_say_ = std::move(parts);
  SpeakNext();
}

void Voice::SpeakNext() {
  while (!to_say_.empty()) {
    const Part part = std::move(to_say_.front());
    to_say_.pop_front();
    ISpObjectToken* token = part.arabic ? arabic_.Get() : english_.Get();
    if (!token) continue;  // Windows has no voice for this language
    voice_->SetVoice(token);
    saying_own_name_ = part.text.find(L"9S") != std::wstring::npos;
    const bool lower = part.arabic && lower_arabic_;
    const std::wstring text = lower ? Lower(part.text) : part.text;
    if (SUCCEEDED(voice_->Speak(text.c_str(), SPF_ASYNC | (lower ? SPF_IS_XML : SPF_IS_NOT_XML), &saying_))) return;
  }
  saying_ = 0;
  Send("spoken");
}

void Voice::StopSpeaking() {
  CloseSound();
  to_say_.clear();
  if (saying_ && voice_) voice_->Speak(nullptr, SPF_ASYNC | SPF_PURGEBEFORESPEAK, nullptr);
  saying_ = 0;
}

// ---- the natural voice ----

bool Voice::BeginSound(bool own_name) {
  StopSpeaking();
  constexpr DWORD kSoundRate = 24000;
  WAVEFORMATEX format{WAVE_FORMAT_PCM, 1, kSoundRate, kSoundRate * 2, 2, 16, 0};
  if (::waveOutOpen(&speaker_, WAVE_MAPPER, &format, reinterpret_cast<DWORD_PTR>(window_), 0, CALLBACK_WINDOW) !=
      MMSYSERR_NOERROR) {
    speaker_ = nullptr;
    return false;
  }
  saying_own_name_ = own_name;
  more_sound_ = true;
  return true;
}

void Voice::AddSound(const std::vector<uint8_t>& sound) {
  if (!speaker_ || sound.size() < 2) return;
  auto piece = std::make_unique<Piece>();
  piece->sound.assign(sound.begin(), sound.end() - sound.size() % 2);
  piece->header = {};
  piece->header.lpData = reinterpret_cast<LPSTR>(piece->sound.data());
  piece->header.dwBufferLength = static_cast<DWORD>(piece->sound.size());
  if (::waveOutPrepareHeader(speaker_, &piece->header, sizeof(WAVEHDR)) != MMSYSERR_NOERROR) return;
  if (::waveOutWrite(speaker_, &piece->header, sizeof(WAVEHDR)) != MMSYSERR_NOERROR) {
    ::waveOutUnprepareHeader(speaker_, &piece->header, sizeof(WAVEHDR));
    return;
  }
  pieces_.push_back(std::move(piece));
}

void Voice::EndSound() {
  more_sound_ = false;
  OnPlayed();
}

void Voice::OnPlayed() {
  if (!speaker_) return;
  while (!pieces_.empty() && (pieces_.front()->header.dwFlags & WHDR_DONE)) {
    ::waveOutUnprepareHeader(speaker_, &pieces_.front()->header, sizeof(WAVEHDR));
    pieces_.pop_front();
  }
  if (more_sound_ || !pieces_.empty()) return;
  CloseSound();
  Send("spoken");
}

void Voice::CloseSound() {
  if (!speaker_) return;
  const HWAVEOUT closing = speaker_;
  speaker_ = nullptr;
  more_sound_ = false;
  ::waveOutReset(closing);
  for (auto& piece : pieces_) ::waveOutUnprepareHeader(closing, &piece->header, sizeof(WAVEHDR));
  pieces_.clear();
  ::waveOutClose(closing);
  // As in CloseMicrophone.
  MSG message;
  while (::PeekMessageW(&message, window_, MM_WOM_OPEN, MM_WOM_DONE, PM_REMOVE)) {
  }
}

void Voice::OnSpeechEvents() {
  if (!voice_) return;
  bool ended = false;
  SPEVENT event{};
  while (voice_->GetEvents(1, &event, nullptr) == S_OK) {
    if (event.eEventId == SPEI_END_INPUT_STREAM && saying_ && event.ulStreamNum == saying_) ended = true;
  }
  if (ended) SpeakNext();
}

std::optional<LRESULT> Voice::HandleMessage(UINT message, WPARAM wparam, LPARAM lparam) {
  switch (message) {
    case MM_WIM_DATA:
      if (microphone_ && reinterpret_cast<HWAVEIN>(wparam) == microphone_) OnSound(reinterpret_cast<WAVEHDR*>(lparam));
      return 0;
    case MM_WOM_DONE:
      if (speaker_ && reinterpret_cast<HWAVEOUT>(wparam) == speaker_) OnPlayed();
      return 0;
    case kWakeMessage:
      while (const auto heard = wake_word_.Next()) OnWake(*heard);
      return 0;
    case kSpeechMessage:
      OnSpeechEvents();
      return 0;
    case WM_TIMER:
      if (wparam != kWatchTimer) break;
      CheckMicrophone();
      return 0;
    case WM_POWERBROADCAST:
      if (wparam == PBT_APMRESUMEAUTOMATIC || wparam == PBT_APMRESUMESUSPEND) reopen_ = true;
      break;  // for Flutter too
    case WM_HOTKEY:
      if (wparam == kShortcutId) Send("shortcut");
      return 0;
  }
  return std::nullopt;
}
