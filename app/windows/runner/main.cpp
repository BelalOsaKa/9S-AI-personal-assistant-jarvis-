#include <flutter/dart_project.h>
#include <flutter/flutter_view_controller.h>
#include <windows.h>

#include <algorithm>

#include "flutter_window.h"
#include "shell.h"
#include "utils.h"

constexpr wchar_t kWindowTitle[] = L"9S";

int APIENTRY wWinMain(_In_ HINSTANCE instance, _In_opt_ HINSTANCE prev,
                      _In_ wchar_t *command_line, _In_ int show_command) {
  // Only one 9S at a time: a second start shows the window of the first. Found by its type too: a folder can be called 9S.
  ::CreateMutexW(nullptr, FALSE, L"Local\\NinesApp");
  if (::GetLastError() == ERROR_ALREADY_EXISTS) {
    if (HWND first = ::FindWindowW(L"FLUTTER_RUNNER_WIN32_WINDOW", kWindowTitle)) {
      DWORD process = 0;
      ::GetWindowThreadProcessId(first, &process);
      ::AllowSetForegroundWindow(process);
      ::PostMessageW(first, Shell::ShowWindowMessage(), 0, 0);
    }
    return EXIT_SUCCESS;
  }

  // Attach to console when present (e.g., 'flutter run') or create a
  // new console when running with a debugger.
  if (!::AttachConsole(ATTACH_PARENT_PROCESS) && ::IsDebuggerPresent()) {
    CreateAndAttachConsole();
  }

  // Initialize COM, so that it is available for use in the library and/or
  // plugins.
  ::CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);

  flutter::DartProject project(L"data");

  std::vector<std::string> command_line_arguments =
      GetCommandLineArguments();

  const bool hidden = std::find(command_line_arguments.begin(), command_line_arguments.end(),
                                "--hidden") != command_line_arguments.end();

  project.set_dart_entrypoint_arguments(std::move(command_line_arguments));

  FlutterWindow window(project, hidden);
  Win32Window::Size size(1080, 760);
  // In the middle of the main screen. Sizes here are before display scaling.
  const double scale = ::GetDpiForSystem() / 96.0;
  const int left = static_cast<int>((::GetSystemMetrics(SM_CXSCREEN) / scale - 1080) / 2);
  const int top = static_cast<int>((::GetSystemMetrics(SM_CYSCREEN) / scale - 800) / 2);
  Win32Window::Point origin(std::max(left, 0), std::max(top, 0));
  if (!window.Create(kWindowTitle, origin, size)) {
    return EXIT_FAILURE;
  }
  window.SetQuitOnClose(true);

  ::MSG msg;
  while (::GetMessage(&msg, nullptr, 0, 0)) {
    ::TranslateMessage(&msg);
    ::DispatchMessage(&msg);
  }

  ::CoUninitialize();
  return EXIT_SUCCESS;
}
