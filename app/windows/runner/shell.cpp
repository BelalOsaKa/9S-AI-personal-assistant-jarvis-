#include "shell.h"

#include <flutter/standard_method_codec.h>
#include <shellapi.h>
#include <strsafe.h>

#include "resource.h"

namespace {

constexpr UINT kTrayMessage = WM_APP + 1;
constexpr UINT kExitMessage = WM_APP + 2;
constexpr UINT kIconId = 1;
constexpr UINT kMenuOpen = 1;
constexpr UINT kMenuQuit = 2;
constexpr wchar_t kRunKey[] = L"Software\\Microsoft\\Windows\\CurrentVersion\\Run";
constexpr wchar_t kRunName[] = L"9S";

std::wstring Wide(const std::string& text) {
  if (text.empty()) return L"";
  const int size = static_cast<int>(text.size());
  std::wstring out(::MultiByteToWideChar(CP_UTF8, 0, text.data(), size, nullptr, 0), L'\0');
  ::MultiByteToWideChar(CP_UTF8, 0, text.data(), size, out.data(), static_cast<int>(out.size()));
  return out;
}

std::string Text(const flutter::EncodableMap& map, const char* key) {
  const auto it = map.find(flutter::EncodableValue(key));
  if (it == map.end()) return "";
  const auto* value = std::get_if<std::string>(&it->second);
  return value ? *value : "";
}

NOTIFYICONDATAW IconData(HWND window) {
  NOTIFYICONDATAW data{};
  data.cbSize = sizeof(data);
  data.hWnd = window;
  data.uID = kIconId;
  return data;
}

// The command Windows should run at sign-in: this program, starting hidden.
std::wstring StartCommand() {
  wchar_t path[MAX_PATH];
  const DWORD length = ::GetModuleFileNameW(nullptr, path, MAX_PATH);
  if (length == 0 || length == MAX_PATH) return L"";
  return L"\"" + std::wstring(path) + L"\" --hidden";
}

bool StartsWithWindows() {
  wchar_t value[MAX_PATH + 32];
  DWORD size = sizeof(value);
  return ::RegGetValueW(HKEY_CURRENT_USER, kRunKey, kRunName, RRF_RT_REG_SZ, nullptr, value, &size) ==
             ERROR_SUCCESS &&
         StartCommand() == value;  // false if it points to an old copy
}

void SetStartsWithWindows(bool on) {
  if (!on) {
    ::RegDeleteKeyValueW(HKEY_CURRENT_USER, kRunKey, kRunName);
    return;
  }
  const std::wstring command = StartCommand();
  if (command.empty()) return;
  ::RegSetKeyValueW(HKEY_CURRENT_USER, kRunKey, kRunName, REG_SZ, command.c_str(),
                    static_cast<DWORD>((command.size() + 1) * sizeof(wchar_t)));
}

bool IsWebLink(const std::wstring& link) {
  return link.rfind(L"https://", 0) == 0 || link.rfind(L"http://", 0) == 0;
}

}  // namespace

UINT Shell::ShowWindowMessage() {
  static const UINT message = ::RegisterWindowMessageW(L"NinesShowWindow");
  return message;
}

Shell::Shell(HWND window, flutter::BinaryMessenger* messenger) : window_(window) {
  AddIcon();
  channel_ = std::make_unique<flutter::MethodChannel<flutter::EncodableValue>>(
      messenger, "nines/shell", &flutter::StandardMethodCodec::GetInstance());
  channel_->SetMethodCallHandler([this](const auto& call, auto result) {
    const std::string& name = call.method_name();
    const auto* args = call.arguments();
    if (name == "notify" && args && std::holds_alternative<flutter::EncodableMap>(*args)) {
      const auto& map = std::get<flutter::EncodableMap>(*args);
      Notify(Wide(Text(map, "title")), Wide(Text(map, "text")));
      result->Success();
    } else if (name == "openLink" && args && std::holds_alternative<std::string>(*args)) {
      const std::wstring link = Wide(std::get<std::string>(*args));
      if (IsWebLink(link)) ::ShellExecuteW(window_, L"open", link.c_str(), nullptr, nullptr, SW_SHOWNORMAL);
      result->Success();
    } else if (name == "getAutostart") {
      result->Success(flutter::EncodableValue(StartsWithWindows()));
    } else if (name == "setAutostart" && args && std::holds_alternative<bool>(*args)) {
      SetStartsWithWindows(std::get<bool>(*args));
      result->Success(flutter::EncodableValue(StartsWithWindows()));
    } else if (name == "leaveOutOfPictures" && args && std::holds_alternative<bool>(*args)) {
      const DWORD how = std::get<bool>(*args) ? WDA_EXCLUDEFROMCAPTURE : WDA_NONE;
      ::SetWindowDisplayAffinity(window_, how);
      ::SetWindowDisplayAffinity(::FindWindowW(L"NinesAvatar", nullptr), how);  // fails harmlessly without one
      ::SetWindowDisplayAffinity(::FindWindowW(L"NinesThought", nullptr), how);
      result->Success();
    } else if (name == "showWindow") {
      BringToFront();
      result->Success();
    } else if (name == "exit") {
      result->Success();
      ::PostMessage(window_, kExitMessage, 0, 0);  // not now: this runs inside the engine
    } else {
      result->NotImplemented();
    }
  });
}

Shell::~Shell() {
  NOTIFYICONDATAW data = IconData(window_);
  ::Shell_NotifyIconW(NIM_DELETE, &data);
}

void Shell::AddIcon() {
  NOTIFYICONDATAW data = IconData(window_);
  data.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP;
  data.uCallbackMessage = kTrayMessage;
  data.hIcon = static_cast<HICON>(::LoadImageW(::GetModuleHandle(nullptr), MAKEINTRESOURCEW(IDI_APP_ICON), IMAGE_ICON,
                                               ::GetSystemMetrics(SM_CXSMICON), ::GetSystemMetrics(SM_CYSMICON),
                                               LR_SHARED));
  ::StringCchCopyW(data.szTip, ARRAYSIZE(data.szTip), L"9S");
  ::Shell_NotifyIconW(NIM_ADD, &data);
}

void Shell::Notify(const std::wstring& title, const std::wstring& text) {
  NOTIFYICONDATAW data = IconData(window_);
  data.uFlags = NIF_INFO;
  data.dwInfoFlags = NIIF_USER | NIIF_LARGE_ICON;
  ::StringCchCopyW(data.szInfoTitle, ARRAYSIZE(data.szInfoTitle), title.c_str());  // cut if too long
  ::StringCchCopyW(data.szInfo, ARRAYSIZE(data.szInfo), text.c_str());
  ::Shell_NotifyIconW(NIM_MODIFY, &data);
}

void Shell::BringToFront() {
  if (::IsIconic(window_)) {
    ::ShowWindow(window_, SW_RESTORE);
  } else {
    ::ShowWindow(window_, SW_SHOW);
  }
  ::SetForegroundWindow(window_);
}

void Shell::ShowMenu() {
  HMENU menu = ::CreatePopupMenu();
  ::AppendMenuW(menu, MF_STRING, kMenuOpen, L"Open 9S");
  ::AppendMenuW(menu, MF_SEPARATOR, 0, nullptr);
  ::AppendMenuW(menu, MF_STRING, kMenuQuit, L"Quit (no more reminders)");
  ::SetMenuDefaultItem(menu, kMenuOpen, FALSE);
  POINT at;
  ::GetCursorPos(&at);
  ::SetForegroundWindow(window_);  // otherwise the menu stays open when clicking elsewhere
  const int choice =
      ::TrackPopupMenu(menu, TPM_RETURNCMD | TPM_NONOTIFY | TPM_RIGHTBUTTON, at.x, at.y, 0, window_, nullptr);
  ::DestroyMenu(menu);
  if (choice == kMenuOpen) BringToFront();
  if (choice == kMenuQuit) channel_->InvokeMethod("quit", nullptr);
}

std::optional<LRESULT> Shell::HandleMessage(UINT message, WPARAM wparam, LPARAM lparam) {
  static const UINT taskbar_created = ::RegisterWindowMessageW(L"TaskbarCreated");
  if (message == taskbar_created) {  // Explorer restarted, so the icon is gone
    AddIcon();
    return std::nullopt;
  }
  if (message == ShowWindowMessage()) {
    BringToFront();
    return 0;
  }
  switch (message) {
    case WM_CLOSE:
      ::ShowWindow(window_, SW_HIDE);
      return 0;
    case kExitMessage:
      ::DestroyWindow(window_);
      return 0;
    case kTrayMessage:
      if (lparam == WM_LBUTTONUP || lparam == NIN_BALLOONUSERCLICK) BringToFront();
      if (lparam == WM_RBUTTONUP) ShowMenu();
      return 0;
    case WM_GETMINMAXINFO: {
      const double scale = ::GetDpiForWindow(window_) / 96.0;
      auto* info = reinterpret_cast<MINMAXINFO*>(lparam);
      info->ptMinTrackSize.x = static_cast<LONG>(420 * scale);
      info->ptMinTrackSize.y = static_cast<LONG>(560 * scale);
      return 0;
    }
  }
  return std::nullopt;
}
