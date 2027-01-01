// Shows the character in every mood on a light and dark background and saves pictures of the screen there.
//   avatar_test <folder with the poses> <folder for the pictures> [again]
// With "again" it only checks that it goes on moving by itself after it was hidden.
#include <windows.h>

#include <algorithm>
#include <cstdio>
#include <string>

#include "../runner/avatar.h"

namespace {

// Only this program's windows: the real 9S may be running, and must not get these clicks.
HWND Own(const wchar_t* type) {
  for (HWND window = nullptr; (window = ::FindWindowExW(nullptr, window, type, nullptr)) != nullptr;) {
    DWORD process = 0;
    ::GetWindowThreadProcessId(window, &process);
    if (process == ::GetCurrentProcessId()) return window;
  }
  return nullptr;
}

void Wait(DWORD milliseconds) {
  const ULONGLONG end = ::GetTickCount64() + milliseconds;
  MSG message;
  while (::GetTickCount64() < end) {
    while (::PeekMessageW(&message, nullptr, 0, 0, PM_REMOVE)) ::DispatchMessageW(&message);
    ::Sleep(5);
  }
}

LRESULT CALLBACK Backdrop(HWND window, UINT message, WPARAM wparam, LPARAM lparam) {
  if (message != WM_PAINT) return ::DefWindowProcW(window, message, wparam, lparam);
  PAINTSTRUCT paint;
  const HDC canvas = ::BeginPaint(window, &paint);
  RECT area;
  ::GetClientRect(window, &area);
  RECT half = area;
  half.right /= 2;
  const HBRUSH light = ::CreateSolidBrush(RGB(236, 238, 242)), dark = ::CreateSolidBrush(RGB(24, 26, 32));
  ::FillRect(canvas, &area, dark);
  ::FillRect(canvas, &half, light);
  ::DeleteObject(light);
  ::DeleteObject(dark);
  ::EndPaint(window, &paint);
  return 0;
}

void Save(const RECT& area, const std::string& path) {
  const int width = area.right - area.left, height = area.bottom - area.top;
  const HDC screen = ::GetDC(nullptr), memory = ::CreateCompatibleDC(screen);
  BITMAPINFO info{};
  info.bmiHeader = {sizeof(BITMAPINFOHEADER), width, -height, 1, 32, BI_RGB};
  void* pixels = nullptr;
  const HBITMAP bitmap = ::CreateDIBSection(screen, &info, DIB_RGB_COLORS, &pixels, nullptr, 0);
  const HGDIOBJ old = ::SelectObject(memory, bitmap);
  ::BitBlt(memory, 0, 0, width, height, screen, area.left, area.top, SRCCOPY | CAPTUREBLT);
  FILE* file = nullptr;
  if (::fopen_s(&file, path.c_str(), "wb") == 0) {
    const DWORD size = width * height * 4;
    BITMAPFILEHEADER head{0x4D42, static_cast<DWORD>(sizeof(BITMAPFILEHEADER) + sizeof(BITMAPINFOHEADER) + size), 0, 0,
                          sizeof(BITMAPFILEHEADER) + sizeof(BITMAPINFOHEADER)};
    ::fwrite(&head, sizeof(head), 1, file);
    ::fwrite(&info.bmiHeader, sizeof(BITMAPINFOHEADER), 1, file);
    ::fwrite(pixels, size, 1, file);
    ::fclose(file);
  }
  ::SelectObject(memory, old);
  ::DeleteObject(bitmap);
  ::DeleteDC(memory);
  ::ReleaseDC(nullptr, screen);
}

}  // namespace

int wmain(int count, wchar_t** args) {
  if (count < 3) return 2;
  ::SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
  char out[MAX_PATH];
  ::WideCharToMultiByte(CP_ACP, 0, args[2], -1, out, MAX_PATH, nullptr, nullptr);

  WNDCLASSW type{};
  type.lpfnWndProc = Backdrop;
  type.hInstance = ::GetModuleHandle(nullptr);
  type.lpszClassName = L"AvatarBackdrop";
  ::RegisterClassW(&type);
  const RECT area{200, 200, 620, 540};
  const HWND backdrop = ::CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, type.lpszClassName, L"",
                                          WS_POPUP, area.left, area.top, 420, 340, nullptr, nullptr, type.hInstance, nullptr);
  ::ShowWindow(backdrop, SW_SHOWNOACTIVATE);

  int taps = 0, moves = 0;
  Avatar avatar([&](const std::string& name, const Avatar::Place&) { ++(name == "tap" ? taps : moves); });
  if (avatar.Show(L"C:\\no\\such\\folder", {})) return 3;
  Avatar::Place place;
  place.x = 410;
  place.y = 520;
  place.known = true;
  if (!avatar.Show(args[1], place)) return 4;
  if (count > 3) {
    Wait(9000);
    const std::string first = avatar.playing();
    avatar.Hide();
    avatar.Show(args[1], place);
    Wait(9000);
    const std::string second = avatar.playing();
    ::printf("after 9 s: %s, and after hiding, again: %s\n", first.c_str(), second.c_str());
    return first.rfind("idle-", 0) == 0 && second.rfind("idle-", 0) == 0 ? 0 : 5;
  }
  int picture = 0;
  const auto shoot = [&](const std::string& name) {
    char number[8];
    ::sprintf_s(number, "%02d", picture++);
    Save(area, std::string(out) + "\\" + number + "_" + name + ".bmp");
  };
  Wait(700);
  shoot("hello");
  Wait(1800);
  shoot("idle");
  for (const char* mood : {"listening", "understanding", "working", "speaking", "asking", "offline", "searching",
                           "reading", "mail", "calendar", "reminder", "memory", "opening", "files", "deleting", "volume",
                           "music", "camera", "looking", "power", "greeting", "thanks", "fighting", "no such mood"}) {
    avatar.SetMood(mood);
    avatar.SetLevel(std::string(mood) == "listening" ? 0.8 : 0);
    Wait(450);
    shoot(mood);
    if (std::string(mood) == "working" || std::string(mood) == "speaking") {
      Wait(std::string(mood) == "working" ? 170 : 1500);
      shoot(mood);
    }
  }
  avatar.SetMood("idle");
  for (const char* act : {"idle-stroll", "idle-run", "idle-practice", "idle-sit", "idle-crouch", "idle-stretch", "idle-bow",
                          "idle-hop", "idle-read", "idle-dance", "idle-pod"}) {
    avatar.Play(act);
    const bool walks = std::string(act) == "idle-stroll" || std::string(act) == "idle-run";
    Wait(std::string(act) == "idle-hop" ? 230 : walks ? 800 : 1900);
    shoot(act);
  }
  // Left out of pictures of the screen, so that 9S sees what is behind it.
  avatar.Play("idle-sit");
  Wait(500);
  const HWND self = Own(L"NinesAvatar");
  const BOOL left_out = ::SetWindowDisplayAffinity(self, WDA_EXCLUDEFROMCAPTURE);
  Wait(200);
  shoot(left_out ? "left_out" : "left_out_failed");
  ::SetWindowDisplayAffinity(self, WDA_NONE);
  avatar.Play("done");
  for (int i = 0; i < 3; ++i) {
    Wait(i ? 270 : 130);
    shoot("done");
  }
  Wait(900);
  shoot("idle_again");

  const HWND window = Own(L"NinesAvatar");
  ::SendMessageW(window, WM_LBUTTONDOWN, 0, 0);
  ::SendMessageW(window, WM_LBUTTONUP, 0, 0);
  ::printf("taps %d, moves %d, took the keyboard: %s\n", taps, moves, ::GetForegroundWindow() == window ? "yes" : "no");

  // How much work it is to keep it moving. The last line is this test program itself.
  const auto measure = [](const char* name) {
    const auto used = [] {
      FILETIME a, b, kernel, user;
      ::GetProcessTimes(::GetCurrentProcess(), &a, &b, &kernel, &user);
      const auto ticks = [](FILETIME f) { return (static_cast<ULONGLONG>(f.dwHighDateTime) << 32) | f.dwLowDateTime; };
      return ticks(kernel) + ticks(user);
    };
    const ULONGLONG before = used();
    Wait(4000);
    ::printf("%-10s %.1f%% of one processor core\n", name, (used() - before) / 10000.0 / 4000 * 100);
  };
  for (const char* mood : {"idle", "speaking", "working"}) {
    avatar.SetMood(mood);
    measure(mood);
  }
  // Clouds: above, beside when there is no room above, one after another, and a click on the cross.
  ::SetWindowPos(backdrop, nullptr, 100, 0, 640, 560, SWP_NOZORDER | SWP_NOACTIVATE);
  ::InvalidateRect(backdrop, nullptr, FALSE);
  const RECT wide{100, 0, 740, 560};
  avatar.SetMood("idle");
  avatar.Think(L"\u23F0 Physics exam tomorrow at 9:00. Don't forget your calculator!");
  avatar.Think(L"\u23F0 \u0645\u062A\u0646\u0633\u0627\u0634 \u062A\u0630\u0627\u0643\u0631 \u0641\u064A\u0632\u064A\u0627 \u0627\u0644\u0646\u0647\u0627\u0631\u062F\u0629 \u0627\u0644\u0633\u0627\u0639\u0629 8");
  std::wstring much;
  for (int i = 0; i < 30; ++i) much += L"Good morning, here is your day. ";
  avatar.Think(much);
  avatar.Play("reminder");
  int closed = 0;
  for (const char* name : {"cloud_english", "cloud_arabic", "cloud_long"}) {
    Wait(700);
    Save(wide, std::string(out) + "\\z_" + name + ".bmp");
    const HWND cloud = Own(L"NinesThought");
    RECT box{};
    ::GetClientRect(cloud, &box);
    const int inset = static_cast<int>(20 * ::GetDpiForWindow(cloud) / 96.0);
    ::SendMessageW(cloud, WM_LBUTTONUP, 0, MAKELPARAM(box.right - inset, inset));
    ++closed;
  }
  Wait(200);
  const bool gone = Own(L"NinesThought") == nullptr;
  const int before = moves;
  avatar.Think(L"This waits until the work is done");
  avatar.SetStep(L"Click \u201CSave\u201D\n(click here or Esc to stop)");
  Wait(700);
  DWORD hidden = 0;
  ::GetWindowDisplayAffinity(Own(L"NinesThought"), &hidden);
  ::SetWindowDisplayAffinity(Own(L"NinesThought"), WDA_NONE);  // only for this picture
  Wait(100);
  Save(wide, std::string(out) + "\\z_step.bmp");
  ::SendMessageW(Own(L"NinesThought"), WM_LBUTTONUP, 0, 0);
  const bool stops = moves == before + 1;
  avatar.SetStep(L"");
  Wait(500);
  Save(wide, std::string(out) + "\\z_waited.bmp");
  ::printf("a step: left out of pictures %s, a click stops %s\n", hidden == WDA_EXCLUDEFROMCAPTURE ? "yes" : "no", stops ? "yes" : "no");
  moves = before;
  ::printf("clouds closed one by one: %s\n", gone && closed == 3 ? "yes" : "no");
  avatar.Hide();
  measure("(hidden)");
  ::DestroyWindow(backdrop);
  return taps == 1 && moves == 0 ? 0 : 1;
}
