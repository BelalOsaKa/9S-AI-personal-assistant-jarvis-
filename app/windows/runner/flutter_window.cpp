#include "flutter_window.h"

#include <flutter/standard_method_codec.h>

#include <optional>
#include <string>

#include "flutter/generated_plugin_registrant.h"

FlutterWindow::FlutterWindow(const flutter::DartProject& project, bool hidden)
    : project_(project), hidden_(hidden) {}

FlutterWindow::~FlutterWindow() {}

bool FlutterWindow::OnCreate() {
  if (!Win32Window::OnCreate()) {
    return false;
  }

  RECT frame = GetClientArea();

  // The size here must match the window dimensions to avoid unnecessary surface
  // creation / destruction in the startup path.
  flutter_controller_ = std::make_unique<flutter::FlutterViewController>(
      frame.right - frame.left, frame.bottom - frame.top, project_);
  // Ensure that basic setup of the controller was successful.
  if (!flutter_controller_->engine() || !flutter_controller_->view()) {
    return false;
  }
  RegisterPlugins(flutter_controller_->engine());
  shell_ = std::make_unique<Shell>(GetHandle(), flutter_controller_->engine()->messenger());
  voice_ = std::make_unique<Voice>(GetHandle(), flutter_controller_->engine()->messenger());
  ConnectAvatar();
  SetChildContent(flutter_controller_->view()->GetNativeWindow());

  flutter_controller_->engine()->SetNextFrameCallback([&]() {
    if (!hidden_) this->Show();
  });

  // Flutter can complete the first frame before the "show window" callback is
  // registered. The following call ensures a frame is pending to ensure the
  // window is shown. It is a no-op if the first frame hasn't completed yet.
  flutter_controller_->ForceRedraw();

  return true;
}

namespace {

std::wstring Wide(const std::string& text) {
  const int length = static_cast<int>(text.size());
  std::wstring wide(::MultiByteToWideChar(CP_UTF8, 0, text.data(), length, nullptr, 0), L'\0');
  ::MultiByteToWideChar(CP_UTF8, 0, text.data(), length, wide.data(), static_cast<int>(wide.size()));
  return wide;
}

}  // namespace

void FlutterWindow::ConnectAvatar() {
  using flutter::EncodableMap;
  using flutter::EncodableValue;
  avatar_channel_ = std::make_unique<flutter::MethodChannel<EncodableValue>>(
      flutter_controller_->engine()->messenger(), "nines/avatar", &flutter::StandardMethodCodec::GetInstance());
  avatar_ = std::make_unique<Avatar>([this](const std::string& name, const Avatar::Place& place) {
    avatar_channel_->InvokeMethod(name, std::make_unique<EncodableValue>(EncodableMap{
                                            {EncodableValue("x"), EncodableValue(place.x)},
                                            {EncodableValue("y"), EncodableValue(place.y)},
                                            {EncodableValue("size"), EncodableValue(place.size)}}));
  });
  avatar_channel_->SetMethodCallHandler([this](const auto& call, auto result) {
    const std::string& name = call.method_name();
    const auto* args = call.arguments();
    const auto* text = args ? std::get_if<std::string>(args) : nullptr;
    const auto* number = args ? std::get_if<double>(args) : nullptr;
    const auto* map = args ? std::get_if<EncodableMap>(args) : nullptr;
    if (name == "show" && map) {
      const auto get = [&](const char* key) {
        const auto it = map->find(EncodableValue(key));
        return it == map->end() ? EncodableValue() : it->second;
      };
      const EncodableValue folder = get("folder"), x = get("x"), y = get("y"), size = get("size");
      Avatar::Place place;
      if (std::holds_alternative<int32_t>(x) && std::holds_alternative<int32_t>(y)) {
        place.x = std::get<int32_t>(x);
        place.y = std::get<int32_t>(y);
        place.known = true;
      }
      if (std::holds_alternative<double>(size)) place.size = std::get<double>(size);
      const auto* path = std::get_if<std::string>(&folder);
      const std::wstring wide = path ? Wide(*path) : L"";
      result->Success(EncodableValue(!wide.empty() && avatar_->Show(wide, place)));
    } else if (name == "hide") {
      avatar_->Hide();
      result->Success();
    } else if (name == "mood" && text) {
      avatar_->SetMood(*text);
      result->Success();
    } else if (name == "play" && text) {
      avatar_->Play(*text);
      result->Success();
    } else if (name == "think" && text) {
      result->Success(EncodableValue(avatar_->Think(Wide(*text))));
    } else if (name == "step" && text) {
      avatar_->SetStep(Wide(*text));
      result->Success();
    } else if (name == "level" && number) {
      avatar_->SetLevel(*number);
      result->Success();
    } else {
      result->NotImplemented();
    }
  });
}

void FlutterWindow::OnDestroy() {
  avatar_ = nullptr;
  avatar_channel_ = nullptr;
  voice_ = nullptr;
  shell_ = nullptr;
  if (flutter_controller_) {
    flutter_controller_ = nullptr;
  }

  Win32Window::OnDestroy();
}

LRESULT
FlutterWindow::MessageHandler(HWND hwnd, UINT const message,
                              WPARAM const wparam,
                              LPARAM const lparam) noexcept {
  if (shell_) {
    if (const auto result = shell_->HandleMessage(message, wparam, lparam)) {
      return *result;
    }
  }

  if (voice_) {
    if (const auto result = voice_->HandleMessage(message, wparam, lparam)) {
      return *result;
    }
  }

  // Give Flutter, including plugins, an opportunity to handle window messages.
  if (flutter_controller_) {
    std::optional<LRESULT> result =
        flutter_controller_->HandleTopLevelWindowProc(hwnd, message, wparam,
                                                      lparam);
    if (result) {
      return *result;
    }
  }

  switch (message) {
    case WM_FONTCHANGE:
      flutter_controller_->engine()->ReloadSystemFonts();
      break;
  }

  return Win32Window::MessageHandler(hwnd, message, wparam, lparam);
}
