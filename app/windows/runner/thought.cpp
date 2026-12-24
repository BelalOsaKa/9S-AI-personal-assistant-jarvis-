#include "thought.h"

#include <mmsystem.h>
#include <objidl.h>
#include <windowsx.h>

#include <algorithm>
#include <cmath>
#include <cwctype>

namespace Gdiplus {  // its headers expect the min and max that NOMINMAX removes
using std::max;
using std::min;
}  // namespace Gdiplus
#include <gdiplus.h>

namespace {

constexpr wchar_t kClass[] = L"NinesThought";
constexpr double kSeconds = 30;  // how long it stays, counting only while someone is at the computer
constexpr size_t kLongest = 260;
constexpr float kTextWidth = 230, kTextHeight = 130;  // at most, for a scale of 1

bool RightToLeft(const std::wstring& text) {
  for (wchar_t c : text) {
    if (c >= 0x0590 && c <= 0x08FF) return true;
    if (c < 0x0250 && std::iswalpha(c)) return false;
  }
  return false;
}

}  // namespace

Thought::Thought(std::function<void()> on_open, std::function<void()> on_stop)
    : on_open_(std::move(on_open)), on_stop_(std::move(on_stop)) {
  WNDCLASSW type{};
  type.lpfnWndProc = Procedure;
  type.hInstance = ::GetModuleHandle(nullptr);
  type.hCursor = ::LoadCursor(nullptr, IDC_HAND);
  type.lpszClassName = kClass;
  ::RegisterClassW(&type);
}

Thought::~Thought() { Close(); }

void Thought::Add(const std::wstring& text) {
  std::wstring shorter = text;
  if (shorter.size() > kLongest) {
    size_t end = shorter.rfind(L' ', kLongest);
    if (end == std::wstring::npos || end < kLongest / 2) end = kLongest;
    shorter = shorter.substr(0, end) + L" \u2026";
  }
  texts_.push_back(shorter);
  ::PlaySoundW(L"Notification.Default", nullptr, SND_ALIAS | SND_ASYNC | SND_NODEFAULT);
  if (texts_.size() == 1) seen_ = shown_ = 0;
  drawn_ = false;
}

void Thought::SetStep(const std::wstring& step) {
  if (step == step_) return;
  if (step.empty() || step_.empty()) Close();  // a cloud with a step is a window of its own kind
  step_ = step;
  drawn_ = false;
}

void Thought::Clear() {
  texts_.clear();
  step_.clear();
  Close();
}

void Thought::Next() {
  if (!texts_.empty()) texts_.pop_front();
  seen_ = shown_ = 0;
  drawn_ = false;
  if (texts_.empty()) Close();
}

void Thought::Close() {
  if (!window_) return;
  const HWND window = window_;
  window_ = nullptr;
  ::SetWindowLongPtrW(window, GWLP_USERDATA, 0);
  ::DestroyWindow(window);
}

void Thought::Follow(int x, int y, double scale) {
  if (texts_.empty() && step_.empty()) return;
  const ULONGLONG now = ::GetTickCount64();
  if (!window_) {
    window_ = ::CreateWindowExW(WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, kClass, L"9S thought",
                                WS_POPUP, 0, 0, 1, 1, nullptr, nullptr, ::GetModuleHandle(nullptr), this);
    if (!window_) return;
    // 9S must not see its own cloud on the window it works in.
    if (!step_.empty()) ::SetWindowDisplayAffinity(window_, WDA_EXCLUDEFROMCAPTURE);
    last_ = now;
    drawn_ = false;
  }
  const double passed = std::min<double>((now - last_) / 1000.0, 0.5);
  last_ = now;

  POINT mouse{};
  RECT area{};
  ::GetCursorPos(&mouse);
  ::GetWindowRect(window_, &area);
  LASTINPUTINFO input{sizeof(input)};
  ::GetLastInputInfo(&input);
  const bool someone = ::GetTickCount() - input.dwTime < 10000;
  if (someone && step_.empty() && !::PtInRect(&area, mouse)) seen_ += passed;
  if (seen_ > kSeconds) {
    Next();
    if (!window_) return;
  }

  const bool appears = shown_ < 1;
  shown_ = std::min(1.0, shown_ + passed / 0.25);
  if (drawn_ && !appears && std::abs(x - x_) < 2 && std::abs(y - y_) < 2 && scale == scale_) return;
  MONITORINFO screen{sizeof(screen)};
  ::GetMonitorInfoW(::MonitorFromPoint({x, y}, MONITOR_DEFAULTTONEAREST), &screen);
  Draw(x, y, scale, screen.rcWork);
  ::ShowWindow(window_, SW_SHOWNOACTIVATE);
  x_ = x;
  y_ = y;
  scale_ = scale;
  drawn_ = true;
}

void Thought::Draw(int head_x, int head_y, double scale, const RECT& screen) {
  using Gdiplus::REAL;
  // Text must stay readable next to a small character.
  const REAL s = static_cast<REAL>(std::max(scale, ::GetDpiForWindow(window_) / 96.0));
  const std::wstring& text = step_.empty() ? texts_.front() : step_;
  const Gdiplus::FontFamily family(L"Segoe UI");
  const Gdiplus::Font font(&family, 14 * s, Gdiplus::FontStyleRegular, Gdiplus::UnitPixel);
  Gdiplus::StringFormat format(Gdiplus::StringFormatFlagsLineLimit |  // no half lines
                               (RightToLeft(text) ? Gdiplus::StringFormatFlagsDirectionRightToLeft : 0));
  format.SetTrimming(Gdiplus::StringTrimmingEllipsisWord);
  Gdiplus::RectF needed;
  {
    Gdiplus::Bitmap dot(1, 1, PixelFormat32bppPARGB);
    Gdiplus::Graphics ruler(&dot);
    ruler.SetTextRenderingHint(Gdiplus::TextRenderingHintAntiAlias);
    ruler.MeasureString(text.c_str(), -1, &font, Gdiplus::RectF(0, 0, kTextWidth * s, kTextHeight * s), &format, &needed);
  }
  const REAL text_width = std::max(needed.Width + 2 * s, 70 * s), text_height = needed.Height + 2 * s;

  // The cloud is a box with round lumps along its edge; three puffs lead from it to the head.
  const REAL lump = 27 * s, pad = 11 * s, line = std::max<REAL>(1.5f, 1.6f * s);
  const REAL box_width = text_width + 2 * pad + 12 * s, box_height = text_height + 2 * pad;
  const REAL edge = lump * 0.62f + line + 1;
  const int width = static_cast<int>(std::ceil(box_width + 2 * edge));
  const int cloud = static_cast<int>(std::ceil(box_height + 2 * edge)), tail = static_cast<int>(44 * s);
  const int height = cloud + tail;

  // Above the head, or beside it when there is no room above.
  int left = head_x - width / 2, top = head_y - height;
  const bool beside = top < screen.top;
  if (beside) {
    const int away = static_cast<int>(70 * s);
    left = head_x > (screen.left + screen.right) / 2 ? head_x - away - width : head_x + away;
    top = screen.top;
  }
  left = std::clamp<int>(left, screen.left, std::max<int>(screen.left, screen.right - width));

  BITMAPINFO info{};
  info.bmiHeader = {sizeof(BITMAPINFOHEADER), width, -height, 1, 32, BI_RGB};
  void* pixels = nullptr;
  const HDC canvas = ::CreateCompatibleDC(nullptr);
  const HBITMAP bitmap = ::CreateDIBSection(nullptr, &info, DIB_RGB_COLORS, &pixels, nullptr, 0);
  if (!canvas || !bitmap) {
    if (bitmap) ::DeleteObject(bitmap);
    if (canvas) ::DeleteDC(canvas);
    return;
  }
  const HGDIOBJ old = ::SelectObject(canvas, bitmap);
  {
    Gdiplus::Bitmap target(width, height, width * 4, PixelFormat32bppPARGB, static_cast<BYTE*>(pixels));
    Gdiplus::Graphics g(&target);
    g.Clear(Gdiplus::Color(0, 0, 0, 0));
    g.SetSmoothingMode(Gdiplus::SmoothingModeAntiAlias);
    g.SetTextRenderingHint(Gdiplus::TextRenderingHintAntiAlias);

    const auto shapes = [&](const Gdiplus::Brush& brush, REAL more) {
      const auto circle = [&](REAL x, REAL y, REAL r) {
        g.FillEllipse(&brush, x - r - more, y - r - more, 2 * (r + more), 2 * (r + more));
      };
      g.FillRectangle(&brush, edge - more, edge - more, box_width + 2 * more, box_height + 2 * more);
      const auto lumps = [&](REAL length, auto place) {
        const int count = std::max(2, static_cast<int>(std::lround(length / (lump * 1.25f))));
        for (int i = 0; i <= count; ++i) {
          const bool corner = i == 0 || i == count;
          place(length * i / count, lump * (corner ? 0.55f : i % 2 ? 1.0f : 0.8f));
        }
      };
      lumps(box_width, [&](REAL at, REAL r) {
        circle(edge + at, edge + r * 0.4f, r);
        circle(edge + at, edge + box_height - r * 0.4f, r);
      });
      lumps(box_height, [&](REAL at, REAL r) {
        circle(edge + r * 0.4f, edge + at, r);
        circle(edge + box_width - r * 0.4f, edge + at, r);
      });
      if (!beside) {
        const REAL to = std::clamp(static_cast<REAL>(head_x - left), 6 * s, width - 6 * s);
        const REAL from = to + (width / 2.0f - to) * 0.35f;
        const REAL sizes[] = {7 * s, 5 * s, 3 * s}, down[] = {0.2f, 0.55f, 0.85f};
        for (int i = 0; i < 3; ++i) circle(from + (to - from) * down[i], cloud + tail * down[i], sizes[i]);
      }
    };
    shapes(Gdiplus::SolidBrush(Gdiplus::Color(255, 24, 25, 29)), line);
    shapes(Gdiplus::SolidBrush(Gdiplus::Color(255, 245, 243, 238)), 0);

    const Gdiplus::SolidBrush ink(Gdiplus::Color(255, 24, 25, 29));
    g.DrawString(text.c_str(), -1, &font, Gdiplus::RectF(edge + pad, edge + pad, text_width, text_height + 4 * s), &format, &ink);

    const REAL cx = edge + box_width - 7 * s, cy = edge + 7 * s, arm = 3.6f * s;
    Gdiplus::Pen pen(Gdiplus::Color(255, 130, 130, 132), 1.6f * s);
    g.DrawLine(&pen, cx - arm, cy - arm, cx + arm, cy + arm);
    g.DrawLine(&pen, cx - arm, cy + arm, cx + arm, cy - arm);
    const int reach = static_cast<int>(12 * s);
    cross_ = {static_cast<int>(cx) - reach, static_cast<int>(cy) - reach, static_cast<int>(cx) + reach, static_cast<int>(cy) + reach};
  }
  POINT from{0, 0}, to{left, top};
  SIZE size{width, height};
  BLENDFUNCTION blend{AC_SRC_OVER, 0, static_cast<BYTE>(255 * shown_), AC_SRC_ALPHA};
  ::UpdateLayeredWindow(window_, nullptr, &to, &size, canvas, &from, 0, &blend, ULW_ALPHA);
  ::SelectObject(canvas, old);
  ::DeleteObject(bitmap);
  ::DeleteDC(canvas);
}

LRESULT CALLBACK Thought::Procedure(HWND window, UINT message, WPARAM wparam, LPARAM lparam) {
  if (message == WM_NCCREATE) {
    ::SetWindowLongPtrW(window, GWLP_USERDATA,
                        reinterpret_cast<LONG_PTR>(reinterpret_cast<CREATESTRUCTW*>(lparam)->lpCreateParams));
  }
  auto* self = reinterpret_cast<Thought*>(::GetWindowLongPtrW(window, GWLP_USERDATA));
  if (self && self->window_) {
    if (message == WM_MOUSEACTIVATE) return MA_NOACTIVATE;
    if (message == WM_CLOSE) return 0;
    if (message == WM_LBUTTONUP) {
      if (!self->step_.empty()) {
        self->on_stop_();
      } else if (::PtInRect(&self->cross_, {GET_X_LPARAM(lparam), GET_Y_LPARAM(lparam)})) {
        self->Next();
      } else {
        const auto open = self->on_open_;
        self->Clear();  // the chat shows them all
        open();
      }
      return 0;
    }
  }
  return ::DefWindowProcW(window, message, wparam, lparam);
}
