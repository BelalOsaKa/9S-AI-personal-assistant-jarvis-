#include "wake_word.h"

#include <string>

using Microsoft::WRL::ComPtr;

namespace {

constexpr DWORD kWakeRule = 1;
constexpr DWORD kOtherRule = 2;
// The similar phrases below catch nearly all mistakes, so this can be low enough for every accent.
constexpr float kEnough = 0.65f;

constexpr const wchar_t* kWake[] = {L"nine S", L"hey nine S"};
// Similar phrases compete with the wake phrase, so they aren't mistaken for it. Through a laptop
// microphone a real "nine S" sometimes becomes "nines", "nine as" or "nice". Accepting those found
// more calls, but also woke 9S three times in two minutes in a room with background sound.
// Tried with windows/test/voice_test.cpp.
constexpr const wchar_t* kOthers[] = {
    L"nine",       L"ninety",       L"nine is",       L"nine as", L"nine essays", L"nine of",    L"nine six",
    L"nine seven", L"nine yes",     L"nine ten",      L"nines",   L"fine yes",    L"mine yes",   L"nine dollars",
    L"science is", L"nine students", L"sign in",      L"nice",    L"finest",      L"line says",  L"at nine yesterday",
    L"hey",        L"hey Nina",     L"hey nine is",   L"hey nice", L"hey guys"};

// The microphone of wireless headphones is skipped: using it all the time would turn their
// music into phone quality.
bool IsWireless(ISpObjectToken* token) {
  LPWSTR name = nullptr;
  if (FAILED(token->GetStringValue(nullptr, &name)) || !name) return false;
  const std::wstring text(name);
  ::CoTaskMemFree(name);
  return text.rfind(L"Headset (", 0) == 0 || text.find(L"Hands-Free") != std::wstring::npos;
}

ComPtr<ISpObjectToken> Microphone() {
  ComPtr<ISpObjectTokenCategory> category;
  if (FAILED(::CoCreateInstance(CLSID_SpObjectTokenCategory, nullptr, CLSCTX_ALL, IID_PPV_ARGS(&category))) ||
      FAILED(category->SetId(SPCAT_AUDIOIN, FALSE))) {
    return nullptr;
  }
  ComPtr<ISpObjectToken> standard;
  LPWSTR id = nullptr;
  if (SUCCEEDED(category->GetDefaultTokenId(&id)) && id) {
    if (SUCCEEDED(::CoCreateInstance(CLSID_SpObjectToken, nullptr, CLSCTX_ALL, IID_PPV_ARGS(&standard)))) {
      if (FAILED(standard->SetId(SPCAT_AUDIOIN, id, FALSE))) standard = nullptr;
    }
    ::CoTaskMemFree(id);
  }
  if (standard && !IsWireless(standard.Get())) return standard;
  ComPtr<IEnumSpObjectTokens> all;
  if (SUCCEEDED(category->EnumTokens(nullptr, nullptr, &all))) {
    ComPtr<ISpObjectToken> token;
    while (all->Next(1, token.ReleaseAndGetAddressOf(), nullptr) == S_OK) {
      if (!IsWireless(token.Get())) return token;
    }
  }
  return standard;
}

ComPtr<ISpObjectToken> EnglishRecogniser() {
  ComPtr<ISpObjectTokenCategory> category;
  ComPtr<IEnumSpObjectTokens> found;
  ComPtr<ISpObjectToken> token;
  if (SUCCEEDED(::CoCreateInstance(CLSID_SpObjectTokenCategory, nullptr, CLSCTX_ALL, IID_PPV_ARGS(&category))) &&
      SUCCEEDED(category->SetId(SPCAT_RECOGNIZERS, FALSE)) &&
      SUCCEEDED(category->EnumTokens(L"Language=409", nullptr, &found))) {
    found->Next(1, &token, nullptr);
  }
  return token;
}

// The recogniser learns from everything it hears, and a room with a TV teaches it wrong things
// until it misses the phrase. So 9S has its own profile, new at every start, and learning is off.
void UseFreshProfile(ISpRecognizer* recognizer) {
  constexpr wchar_t kProfile[] = L"HKEY_CURRENT_USER\\SOFTWARE\\Microsoft\\Speech\\RecoProfiles\\Tokens\\9S";
  for (const bool create : {false, true}) {
    ComPtr<ISpObjectToken> profile;
    if (FAILED(::CoCreateInstance(CLSID_SpObjectToken, nullptr, CLSCTX_ALL, IID_PPV_ARGS(&profile))) ||
        FAILED(profile->SetId(SPCAT_RECOPROFILES, kProfile, create))) {
      continue;
    }
    if (create) {
      profile->SetStringValue(nullptr, L"9S");
      recognizer->SetRecoProfile(profile.Get());
    } else {
      profile->Remove(nullptr);
    }
  }
  for (const wchar_t* learning : {L"AdaptationOn", L"PersistedBackgroundAdaptation", L"PersistedLanguageModelAdaptation"}) {
    recognizer->SetPropertyNum(learning, 0);
  }
}

template <size_t N>
bool AddRule(ISpRecoGrammar* grammar, DWORD id, const wchar_t* const (&phrases)[N]) {
  SPSTATEHANDLE start;
  if (FAILED(grammar->GetRule(nullptr, id, SPRAF_TopLevel | SPRAF_Active, TRUE, &start))) return false;
  for (const wchar_t* phrase : phrases) {
    if (FAILED(grammar->AddWordTransition(start, nullptr, phrase, L" ", SPWT_LEXICAL, 1.0f, nullptr))) return false;
  }
  return true;
}

}  // namespace

bool WakeWord::Start(HWND window, UINT message, const wchar_t* wav) {
  Stop();
  const ComPtr<ISpObjectToken> engine = EnglishRecogniser();
  if (!engine || FAILED(::CoCreateInstance(CLSID_SpInprocRecognizer, nullptr, CLSCTX_ALL, IID_PPV_ARGS(&recognizer_))) ||
      FAILED(recognizer_->SetRecognizer(engine.Get()))) {
    Stop();
    return false;
  }
  UseFreshProfile(recognizer_.Get());
  bool input = false;
  if (wav) {
    ComPtr<ISpStream> file;
    input = SUCCEEDED(::CoCreateInstance(CLSID_SpStream, nullptr, CLSCTX_ALL, IID_PPV_ARGS(&file))) &&
            SUCCEEDED(file->BindToFile(wav, SPFM_OPEN_READONLY, nullptr, nullptr, 0)) &&
            SUCCEEDED(recognizer_->SetInput(file.Get(), TRUE));
  } else if (const ComPtr<ISpObjectToken> microphone = Microphone()) {
    input = SUCCEEDED(recognizer_->SetInput(microphone.Get(), TRUE));
  }
  if (!input || FAILED(recognizer_->CreateRecoContext(&context_)) ||
      FAILED(context_->SetInterest(SPFEI(SPEI_RECOGNITION) | SPFEI(SPEI_END_SR_STREAM),
                                   SPFEI(SPEI_RECOGNITION) | SPFEI(SPEI_END_SR_STREAM))) ||
      FAILED(context_->SetNotifyWindowMessage(window, message, 0, 0)) ||
      FAILED(context_->CreateGrammar(1, &grammar_)) ||
      FAILED(grammar_->ResetGrammar(MAKELANGID(LANG_ENGLISH, SUBLANG_ENGLISH_US))) ||
      !AddRule(grammar_.Get(), kWakeRule, kWake) || !AddRule(grammar_.Get(), kOtherRule, kOthers) ||
      FAILED(grammar_->Commit(0)) || FAILED(grammar_->SetRuleState(nullptr, nullptr, SPRS_ACTIVE))) {
    Stop();
    return false;
  }
  return true;
}

void WakeWord::Stop() {
  if (context_) context_->SetNotifySink(nullptr);
  // First, or releasing the rest waits until it has gone through all the sound it has.
  if (recognizer_) recognizer_->SetRecoState(SPRST_INACTIVE_WITH_PURGE);
  grammar_ = nullptr;
  context_ = nullptr;
  recognizer_ = nullptr;
}

std::optional<WakeWord::Heard> WakeWord::Next() {
  if (!context_) return std::nullopt;
  SPEVENT event{};
  while (context_->GetEvents(1, &event, nullptr) == S_OK) {
    if (event.eEventId != SPEI_RECOGNITION || event.elParamType != SPET_LPARAM_IS_OBJECT || !event.lParam) continue;
    ComPtr<ISpRecoResult> result;
    result.Attach(reinterpret_cast<ISpRecoResult*>(event.lParam));
    SPPHRASE* phrase = nullptr;
    if (FAILED(result->GetPhrase(&phrase)) || !phrase) continue;
    const ULONG rule = phrase->Rule.ulId;
    const float confidence = phrase->Rule.SREngineConfidence;
    ::CoTaskMemFree(phrase);
    SPRECORESULTTIMES times{};
    if (rule != kWakeRule || confidence < kEnough || FAILED(result->GetResultTimes(&times))) continue;
    return Heard{confidence, times.dwTickCount, static_cast<DWORD>(times.ullLength / 10000),
                 static_cast<double>(times.ullStart) / 1e7};
  }
  return std::nullopt;
}
