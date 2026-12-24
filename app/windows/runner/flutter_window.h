#ifndef RUNNER_FLUTTER_WINDOW_H_
#define RUNNER_FLUTTER_WINDOW_H_

#include <flutter/dart_project.h>
#include <flutter/encodable_value.h>
#include <flutter/flutter_view_controller.h>
#include <flutter/method_channel.h>

#include <memory>

#include "avatar.h"
#include "shell.h"
#include "voice.h"
#include "win32_window.h"

// A window that does nothing but host a Flutter view.
class FlutterWindow : public Win32Window {
 public:
  // Creates a new FlutterWindow hosting a Flutter view running |project|.
  // With |hidden| it starts in the tray, without showing the window.
  FlutterWindow(const flutter::DartProject& project, bool hidden);
  virtual ~FlutterWindow();

 protected:
  // Win32Window:
  bool OnCreate() override;
  void OnDestroy() override;
  LRESULT MessageHandler(HWND window, UINT const message, WPARAM const wparam,
                         LPARAM const lparam) noexcept override;

 private:
  // The project to run.
  flutter::DartProject project_;

  // The Flutter instance hosted by this window.
  std::unique_ptr<flutter::FlutterViewController> flutter_controller_;

  bool hidden_;

  std::unique_ptr<Shell> shell_;

  std::unique_ptr<Voice> voice_;

  // The character on the desktop. The Dart side is lib/avatar.dart.
  void ConnectAvatar();
  std::unique_ptr<flutter::MethodChannel<flutter::EncodableValue>> avatar_channel_;
  std::unique_ptr<Avatar> avatar_;
};

#endif  // RUNNER_FLUTTER_WINDOW_H_
