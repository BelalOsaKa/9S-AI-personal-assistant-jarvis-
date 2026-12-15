#ifndef RUNNER_SHELL_H_
#define RUNNER_SHELL_H_

#include <flutter/binary_messenger.h>
#include <flutter/encodable_value.h>
#include <flutter/method_channel.h>
#include <windows.h>

#include <memory>
#include <optional>
#include <string>

// What only Windows can do for 9S: the tray icon, notifications, starting with Windows, and
// opening links. The Dart side is lib/shell.dart.
class Shell {
 public:
  Shell(HWND window, flutter::BinaryMessenger* messenger);
  ~Shell();

  // Returns a result if the message was for the shell. Closing the window only hides it, so
  // reminders keep arriving; Quit is in the tray menu.
  std::optional<LRESULT> HandleMessage(UINT message, WPARAM wparam, LPARAM lparam);

  // Sent by a second copy of the app, which then closes itself.
  static UINT ShowWindowMessage();

 private:
  void AddIcon();
  void ShowMenu();
  void BringToFront();
  void Notify(const std::wstring& title, const std::wstring& text);

  HWND window_;
  std::unique_ptr<flutter::MethodChannel<flutter::EncodableValue>> channel_;
};

#endif  // RUNNER_SHELL_H_
