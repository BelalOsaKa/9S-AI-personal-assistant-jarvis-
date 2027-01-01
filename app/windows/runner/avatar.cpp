#include "avatar.h"

#include <objidl.h>
#include <shellapi.h>
#include <windowsx.h>

#include <algorithm>
#include <cmath>

namespace Gdiplus {  // its headers expect the min and max that NOMINMAX removes
using std::max;
using std::min;
}  // namespace Gdiplus
#include <gdiplus.h>

namespace {

constexpr wchar_t kClass[] = L"NinesAvatar";
// Must match tools/make_avatar.py.
constexpr int kWidth = 300, kHeight = 260, kMiddle = 150, kFloor = 252;
constexpr int kMargin = 14;  // room above for the bounce and the signs
constexpr UINT_PTR kTimer = 1;
constexpr UINT kTalk = 1, kOpen = 2, kSmall = 3, kMedium = 4, kLarge = 5, kHide = 6, kLook = 7;
constexpr double kSmaller = 0.82;  // the art is a little big for a desktop
constexpr double kSizes[] = {0.6, 0.85, 1.2};
constexpr double kPi = 3.14159265358979;

struct Style {
  double each;  // seconds per pose, 0 to stay
  double fade;  // seconds to blend from one pose to the next
  bool shuffle;
  BYTE red, green, blue;  // the light under its feet
  double glow;
};

Style StyleOf(const std::string& mood) {
  if (mood == "listening") return {0, 0.12, false, 110, 200, 225, 0.75};
  if (mood == "understanding") return {0, 0.12, false, 217, 199, 160, 0.6};
  if (mood == "speaking") return {1.15, 0.12, true, 134, 199, 140, 0.55};
  if (mood == "working") return {0.17, 0, false, 217, 199, 160, 0.75};
  if (mood == "done") return {0.27, 0.04, false, 134, 199, 140, 0.8};
  if (mood == "asking") return {0, 0.12, false, 235, 150, 90, 0.85};
  if (mood == "hello" || mood == "thanks") return {0, 0.12, false, 217, 199, 160, 0.4};
  if (mood == "greeting") return {0.9, 0.12, false, 217, 199, 160, 0.4};
  if (mood == "fighting") return {0.3, 0.04, false, 235, 150, 90, 0.7};
  if (mood == "deleting") return {0.35, 0.04, false, 235, 150, 90, 0.7};
  if (mood == "music") return {0.42, 0.06, false, 134, 199, 140, 0.7};
  if (mood == "searching") return {0.32, 0.05, false, 110, 200, 225, 0.6};
  if (mood == "mail" || mood == "files" || mood == "opening") return {0.3, 0.04, false, 217, 199, 160, 0.7};
  if (mood == "idle-stroll") return {0.2, 0.03, false, 0, 0, 0, 0};
  if (mood == "idle-run") return {0.17, 0, false, 0, 0, 0, 0};
  if (mood == "idle-practice") return {0.45, 0.04, false, 0, 0, 0, 0};
  if (mood == "idle-stretch" || mood == "idle-pod") return {1.3, 0.2, false, 0, 0, 0, 0};
  if (mood == "idle-hop") return {0.4, 0.05, false, 0, 0, 0, 0};
  if (mood == "idle-read") return {2.4, 0.2, false, 0, 0, 0, 0};
  if (mood == "idle-dance") return {0.42, 0.06, false, 0, 0, 0, 0};
  if (mood == "calendar" || mood == "looking" || mood == "memory" || mood == "reminder" || mood == "volume") {
    return {0.8, 0.12, false, 217, 199, 160, 0.6};
  }
  if (mood == "reading" || mood == "camera" || mood == "power") return {0, 0.12, false, 217, 199, 160, 0.6};
  return {0, 0.2, false, 217, 199, 160, 0.0};
}

UINT Pause(const std::string& mood) { return mood == "idle" || mood == "offline" || mood == "resting" ? 90 : 33; }

// How long it does something by itself.
double ActSeconds(const std::string& act) {
  if (act == "idle-stroll") return 8;
  if (act == "idle-run") return 3.6;
  if (act == "idle-practice") return 5.4;
  if (act == "idle-sit" || act == "idle-read") return 9;
  if (act == "idle-crouch" || act == "idle-dance" || act == "idle-pod") return 5;
  if (act == "idle-hop") return 2.4;
  return 2.6;
}

bool ByItself(const std::string& mood) { return mood.rfind("idle-", 0) == 0; }

double Smooth(double x) {
  x = std::clamp(x, 0.0, 1.0);
  return x * x * (3 - 2 * x);
}

}  // namespace

Avatar::Avatar(Event on_event) : on_event_(std::move(on_event)) {
  Gdiplus::GdiplusStartupInput input;
  Gdiplus::GdiplusStartup(&gdiplus_, &input, nullptr);
  WNDCLASSW type{};
  type.lpfnWndProc = Procedure;
  type.hInstance = ::GetModuleHandle(nullptr);
  type.hCursor = ::LoadCursor(nullptr, IDC_HAND);
  type.lpszClassName = kClass;
  ::RegisterClassW(&type);  // fails harmlessly if it is there already
  thought_ = std::make_unique<Thought>([this] { on_event_("open", place_); },
                                       [this] { on_event_("stop", place_); });
}

Avatar::~Avatar() {
  Hide();
  thought_.reset();  // before GDI+ ends
  FreeCanvas();
  poses_.clear();
  if (gdiplus_) Gdiplus::GdiplusShutdown(gdiplus_);
}

bool Avatar::Load(const std::wstring& folder) {
  std::map<std::string, Poses> loaded;
  WIN32_FIND_DATAW entry;
  const HANDLE search = ::FindFirstFileW((folder + L"\\*_*.png").c_str(), &entry);
  if (search == INVALID_HANDLE_VALUE) return false;
  std::map<std::pair<std::string, int>, std::wstring> files;  // so 10 comes after 9
  do {
    const std::wstring name = entry.cFileName;
    const size_t line = name.rfind(L'_');
    std::string mood;
    for (wchar_t c : name.substr(0, line)) mood += c < 128 ? static_cast<char>(c) : '?';
    files[{mood, ::_wtoi(name.c_str() + line + 1)}] = folder + L"\\" + name;
  } while (files.size() < 300 && ::FindNextFileW(search, &entry));
  ::FindClose(search);
  for (const auto& [key, path] : files) {
    const std::string& mood = key.first;
    Gdiplus::Bitmap file(path.c_str());
    if (file.GetLastStatus() != Gdiplus::Ok) continue;
    auto copy = std::make_unique<Picture>();
    copy->pixels.resize(kWidth * kHeight);
    {
      Gdiplus::Bitmap target(kWidth, kHeight, kWidth * 4, PixelFormat32bppPARGB,
                             reinterpret_cast<BYTE*>(copy->pixels.data()));
      Gdiplus::Graphics(&target).DrawImage(&file, 0, 0, kWidth, kHeight);
    }
    RECT used{kWidth, kHeight, 0, 0};
    for (LONG y = 0; y < kHeight; ++y) {
      for (LONG x = 0; x < kWidth; ++x) {
        if (copy->pixels[y * kWidth + x] >> 24 == 0) continue;
        used = {std::min(used.left, x), std::min(used.top, y), std::max(used.right, x + 1), std::max(used.bottom, y + 1)};
      }
    }
    copy->used = used;
    loaded[mood].push_back(std::move(copy));
  }
  if (loaded["idle"].empty()) return false;
  now_ = before_ = nullptr;
  poses_ = std::move(loaded);
  return true;
}

bool Avatar::Show(const std::wstring& folder, const Place& place) {
  if (folder != folder_ && !Load(folder)) return false;
  folder_ = folder;
  place_ = place;
  place_.size = std::clamp(place_.size, 0.4, 2.0);
  if (!window_) {
    window_ = ::CreateWindowExW(WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, kClass, L"9S avatar",
                                WS_POPUP, 0, 0, 1, 1, nullptr, nullptr, ::GetModuleHandle(nullptr), this);
    if (!window_) return false;
  }
  if (!place_.known) {  // bottom right, above the taskbar
    RECT area{};
    ::SystemParametersInfoW(SPI_GETWORKAREA, 0, &area, 0);
    place_.x = area.right - static_cast<int>(kMiddle * Scale()) - 4;
    place_.y = area.bottom - 4;
    place_.known = true;
  }
  KeepOnScreen();
  started_ = ::GetTickCount64();
  time_ = 0;
  // All of these count from here. Otherwise it would stand still after it was hidden, for as long as it had been there before.
  next_check_ = idle_since_ = act_since_ = 0;
  next_act_ = 8;
  Turn(poses_["hello"].empty() ? mood_ : "hello");
  play_until_ = 2.2;
  Paint();
  ::ShowWindow(window_, SW_SHOWNOACTIVATE);
  return true;
}

bool Avatar::Think(const std::wstring& text) {
  if (!window_ || text.empty()) return false;
  thought_->Add(text);
  return true;
}

void Avatar::Hide() {
  if (!window_) return;
  thought_->Clear();
  const HWND window = window_;
  window_ = nullptr;
  ::SetWindowLongPtrW(window, GWLP_USERDATA, 0);
  ::DestroyWindow(window);
}

double Avatar::Scale() const { return kSmaller * place_.size * (window_ ? ::GetDpiForWindow(window_) : 96) / 96.0; }

// A screen may have been unplugged since the last time.
void Avatar::KeepOnScreen() {
  MONITORINFO screen{sizeof(screen)};
  ::GetMonitorInfoW(::MonitorFromPoint({place_.x, place_.y}, MONITOR_DEFAULTTONEAREST), &screen);
  const int half = static_cast<int>(40 * Scale());
  place_.x = std::clamp<int>(place_.x, screen.rcMonitor.left + half, screen.rcMonitor.right - half);
  place_.y = std::clamp<int>(place_.y, screen.rcMonitor.top + half * 3, screen.rcMonitor.bottom);
}

void Avatar::SetMood(const std::string& mood) {
  if (mood == mood_) return;
  mood_ = mood;
  idle_since_ = time_;
  if (ByItself(playing_) || (playing_ == "hello" && mood != "idle")) play_until_ = 0;  // it was called, so it listens at once
  if (window_ && time_ >= play_until_) Turn(mood_);
}

void Avatar::Play(const std::string& mood) {
  if (!window_ || poses_[mood].empty()) return;
  Turn(mood);
  idle_since_ = act_since_ = time_;
  act_seconds_ = ActSeconds(mood);
  const double round = StyleOf(mood).each * poses_[mood].size();
  play_until_ = time_ + (mood == "done" || mood == "fighting" ? round + 0.25
                         : ByItself(mood) ? act_seconds_ : std::max(2.4, round));
}

void Avatar::Turn(const std::string& mood) {
  playing_ = poses_[mood].empty() ? "idle" : mood;
  // Slow breathing needs few pictures, so it costs next to nothing while 9S has nothing to do.
  if (window_) ::SetTimer(window_, kTimer, Pause(playing_), nullptr);
  ChangePose(0, StyleOf(playing_).fade);
}

void Avatar::ChangePose(size_t pose, double fade) {
  const auto& poses = poses_[playing_];
  before_ = now_;
  pod_before_ = pod_now_;
  pose_ = pose % poses.size();
  now_ = poses[pose_].get();
  pod_now_ = playing_ == "idle" || playing_ == "working" ||
             (ByItself(playing_) && playing_ != "idle-practice" && playing_ != "idle-run") ||
             (playing_ != "deleting" && poses_.count("prop_" + playing_) != 0);  // the sword needs the room
  fade_ = fade;
  pose_since_ = time_;
  double each = StyleOf(playing_).each;
  if (playing_ == "speaking") each *= std::uniform_real_distribution<double>(0.6, 1.5)(dice_);
  pose_until_ = each > 0 ? time_ + each : 1e18;
}

void Avatar::Step() {
  time_ = (::GetTickCount64() - started_) / 1000.0;

  if (time_ >= next_check_) {
    next_check_ = time_ + 1;
    BOOL moving = TRUE;
    ::SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, &moving, 0);
    still_ = !moving;
    // Other always-on-top windows may have come above it.
    ::SetWindowPos(window_, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE);
  }

  if (play_until_ > 0 && time_ >= play_until_) {
    play_until_ = 0;
    Turn(mood_);
  } else if (time_ >= pose_until_) {
    const size_t count = poses_[playing_].size();
    size_t next = pose_ + 1;
    if (playing_ == "done" && next >= count) {
      next = pose_;
    } else if (StyleOf(playing_).shuffle && count > 1) {
      next = pose_ + 1 + std::uniform_int_distribution<size_t>(0, count - 2)(dice_);
    }
    ChangePose(next, StyleOf(playing_).fade);
  }

  ActByItself();
  pod_aside_ += ((poses_.count("prop_" + playing_) ? 30 : 0) - pod_aside_) * 0.2;
  turned_ += std::clamp(facing_ - turned_, -0.22, 0.22);
  loud_ += (level_ - loud_) * 0.35;
  Paint();
}

// While there is nothing to do, it does something small every few seconds, and never the same twice in a row.
void Avatar::ActByItself() {
  const bool idle = playing_ == "idle" || playing_ == "resting";
  if (idle && time_ >= next_act_ && !still_ && !pressed_) {
    std::vector<std::string> acts;
    for (const auto& [name, pictures] : poses_) {
      if (ByItself(name) && name != last_act_) acts.push_back(name);
    }
    if (!acts.empty()) {
      const double since = idle_since_;
      last_act_ = acts[std::uniform_int_distribution<size_t>(0, acts.size() - 1)(dice_)];
      Play(last_act_);
      idle_since_ = since;
    }
    // After five quiet minutes it mostly rests.
    const bool tired = time_ - idle_since_ > 300;
    next_act_ = time_ + act_seconds_ + std::uniform_real_distribution<double>(tired ? 40 : 6, tired ? 90 : 16)(dice_);
  } else if (playing_ == "idle" && time_ - idle_since_ > 300 && !poses_["resting"].empty()) {
    Turn("resting");
  }

  facing_ = 1;
  if (playing_ == "idle-stroll" || playing_ == "idle-run") {
    // Out towards the middle of the screen, a short stop, and back to its place.
    MONITORINFO screen{sizeof(screen)};
    ::GetMonitorInfoW(::MonitorFromPoint({place_.x, place_.y}, MONITOR_DEFAULTTONEAREST), &screen);
    const double side = place_.x > (screen.rcMonitor.left + screen.rcMonitor.right) / 2 ? -1 : 1;
    const double far_away = (playing_ == "idle-run" ? 260 : 170) * Scale();
    const double part = std::clamp((time_ - act_since_) / act_seconds_, 0.0, 1.0);
    walk_ = side * far_away * (part < 0.5 ? Smooth(part / 0.48) : Smooth((1 - part) / 0.48));
    facing_ = part < 0.5 ? side : -side;
  } else {
    walk_ *= 0.7;  // called back in the middle of a walk
    if (std::abs(walk_) < 1) walk_ = 0;
  }
}

// Draws a picture standing on the floor, |across| and |tall| times its size. GDI+ can do this too, but
// takes thirty times as long, which matters for something that never stops moving.
void Avatar::Draw(const Picture& picture, double alpha, double across, double up, double tall, double aside) {
  const double scale = Scale(), wide = across * scale, high = tall * scale;
  const double middle = (kMiddle + aside * across) * scale, floor = (kMargin + kFloor - up) * scale;
  const RECT& used = picture.used;
  const double x1 = middle + (used.left - kMiddle) * wide, x2 = middle + (used.right - kMiddle) * wide;
  const int left = std::max(0, static_cast<int>(std::floor(std::min(x1, x2))) - 1);
  const int right = std::min(width_, static_cast<int>(std::ceil(std::max(x1, x2))) + 1);
  const int top = std::max(0, static_cast<int>(std::floor(floor + (used.top - kFloor) * high)) - 1);
  const int bottom = std::min(height_, static_cast<int>(std::ceil(floor + (used.bottom - kFloor) * high)) + 1);
  const int strength = static_cast<int>(std::clamp(alpha, 0.0, 1.0) * 256);

  const auto at = [&](int x, int y) {
    return x < 0 || y < 0 || x >= kWidth || y >= kHeight ? 0u : picture.pixels[y * kWidth + x];
  };
  // Two channels at once; |part| is 0 to 256.
  const auto mix = [](uint32_t a, uint32_t b, uint32_t part) {
    const uint32_t even = ((a & 0xFF00FF) * (256 - part) + (b & 0xFF00FF) * part) >> 8;
    const uint32_t odd = ((a >> 8) & 0xFF00FF) * (256 - part) + ((b >> 8) & 0xFF00FF) * part;
    return (even & 0xFF00FF) | (odd & 0xFF00FF00);
  };
  for (int y = top; y < bottom; ++y) {
    const double from_y = (y + 0.5 - floor) / high + kFloor - 0.5;
    const int sy = static_cast<int>(std::floor(from_y));
    const auto part_y = static_cast<uint32_t>((from_y - sy) * 256);
    uint32_t* row = static_cast<uint32_t*>(pixels_) + static_cast<size_t>(y) * width_;
    for (int x = left; x < right; ++x) {
      const double from_x = (x + 0.5 - middle) / wide + kMiddle - 0.5;
      const int sx = static_cast<int>(std::floor(from_x));
      const auto part_x = static_cast<uint32_t>((from_x - sx) * 256);
      uint32_t color = mix(mix(at(sx, sy), at(sx + 1, sy), part_x), mix(at(sx, sy + 1), at(sx + 1, sy + 1), part_x), part_y);
      if (strength < 256) color = mix(0, color, strength);
      if (color == 0) continue;
      const uint32_t rest = 255 - (color >> 24);
      row[x] = color + mix(0, row[x], rest + (rest >> 7));
    }
  }
}

void Avatar::DrawFigure(const Picture* picture, double alpha, bool with_pod) {
  if (!picture || alpha <= 0.01) return;
  if (playing_ == "offline") alpha *= 0.7;
  const double motion = still_ ? 0 : 1;
  double lift = 0, tall = 1 + 0.008 * motion * std::sin(time_ * 1.9);  // breathing
  if (playing_ == "idle-hop" && pose_ == 0) lift = 26 * motion * std::sin(kPi * std::min(1.0, (time_ - pose_since_) / 0.4));
  if (playing_ == "idle-run" || playing_ == "idle-dance") lift = 4 * motion * std::abs(std::sin(time_ * kPi / 0.34));
  if (playing_ == "working") lift = 5 * motion * std::abs(std::sin(time_ * kPi / 0.34));
  if (playing_ == "speaking") tall += 0.007 * motion * std::sin(time_ * 9) * std::sin(time_ * 2.3);
  if (playing_ == "listening") tall += 0.02 * loud_;
  if (playing_ == "asking") lift = 4 * motion * std::max(0.0, std::sin(time_ * 4));
  const double wide = std::abs(turned_) < 0.12 ? std::copysign(0.12, turned_) : turned_;
  Draw(*picture, alpha, wide, lift, tall);
  double float_up = 3 + 5 * motion * std::sin(time_ * 1.3 + 1), pod_side = pod_aside_;  // the pod floats by itself
  if (playing_ == "idle-pod") {  // and flies a circle over its head
    const double turn = 2 * kPi * Smooth((time_ - act_since_) / act_seconds_);
    pod_side += 70 * (std::cos(turn) - 1);
    float_up -= 22 * (std::cos(turn) - 1) * 0.5 - 8 * std::sin(turn);
  }
  // Drawn mirrored too when the figure is, so it goes aside to the same side.
  if (with_pod && !poses_["pod"].empty()) Draw(*poses_["pod"][0], alpha, wide, float_up, 1, pod_side);
  const auto prop = poses_.find("prop_" + playing_);
  if (prop != poses_.end() && picture == now_) {
    const size_t frame = still_ ? 0 : static_cast<size_t>(time_ / 0.4) % prop->second.size();
    Draw(*prop->second[frame], alpha, 1, float_up + 2 * motion * std::sin(time_ * 1.3 + 0.4), 1, pod_aside_);
  }
}

void Avatar::Paint() {
  const double scale = Scale();
  const int width = static_cast<int>(kWidth * scale), height = static_cast<int>((kHeight + kMargin) * scale);
  if (width != width_ || height != height_ || !pixels_) {
    FreeCanvas();
    BITMAPINFO info{};
    info.bmiHeader = {sizeof(BITMAPINFOHEADER), width, -height, 1, 32, BI_RGB};
    canvas_ = ::CreateCompatibleDC(nullptr);
    bitmap_ = ::CreateDIBSection(nullptr, &info, DIB_RGB_COLORS, &pixels_, nullptr, 0);
    if (!canvas_ || !bitmap_) return FreeCanvas();
    old_ = ::SelectObject(canvas_, bitmap_);
    width_ = width;
    height_ = height;
  }
  {
    Gdiplus::Bitmap target(width, height, width * 4, PixelFormat32bppPARGB, static_cast<BYTE*>(pixels_));
    Gdiplus::Graphics canvas(&target);
    canvas.Clear(Gdiplus::Color(0, 0, 0, 0));
    canvas.SetSmoothingMode(Gdiplus::SmoothingModeAntiAlias);
    canvas.SetPixelOffsetMode(Gdiplus::PixelOffsetModeHalf);
    canvas.ScaleTransform(static_cast<Gdiplus::REAL>(scale), static_cast<Gdiplus::REAL>(scale));

    // The light under its feet says what it is doing, even from the corner of an eye.
    const Style style = StyleOf(playing_);
    if (style.glow > 0) {
      const double pulse = playing_ == "listening" ? 0.55 + 0.45 * loud_ : 0.8 + 0.2 * std::sin(time_ * 4);
      const double half = 62 + (playing_ == "listening" ? 40 * loud_ : 4 * std::sin(time_ * 4));
      const Gdiplus::RectF spot(static_cast<Gdiplus::REAL>(kMiddle - half), static_cast<Gdiplus::REAL>(kMargin + kFloor - 14),
                                static_cast<Gdiplus::REAL>(half * 2), 21);
      Gdiplus::GraphicsPath path;
      path.AddEllipse(spot);
      Gdiplus::PathGradientBrush light(&path);
      light.SetCenterColor(Gdiplus::Color(static_cast<BYTE>(255 * style.glow * pulse), style.red, style.green, style.blue));
      Gdiplus::Color edge(0, style.red, style.green, style.blue);
      int count = 1;
      light.SetSurroundColors(&edge, &count);
      canvas.FillPath(&light, &path);
    }

    canvas.Flush(Gdiplus::FlushIntentionSync);  // the figure is drawn straight onto the picture
    const double blend = fade_ > 0 ? Smooth((time_ - pose_since_) / fade_) : 1;
    if (blend < 1) DrawFigure(before_, 1 - blend, pod_before_);
    DrawFigure(now_, blend, pod_now_);

    const auto dot = [&](double x, double y, double size, double alpha) {
      Gdiplus::SolidBrush shadow(Gdiplus::Color(static_cast<BYTE>(150 * alpha), 15, 16, 19));
      Gdiplus::SolidBrush brush(Gdiplus::Color(static_cast<BYTE>(255 * alpha), style.red, style.green, style.blue));
      const auto circle = [&](Gdiplus::Brush& b, double r) {
        canvas.FillEllipse(&b, static_cast<Gdiplus::REAL>(x - r), static_cast<Gdiplus::REAL>(y - r),
                           static_cast<Gdiplus::REAL>(2 * r), static_cast<Gdiplus::REAL>(2 * r));
      };
      circle(shadow, size + 1.5);
      circle(brush, size);
    };
    if (playing_ == "understanding" || playing_ == "working") {  // three dots: thinking
      for (int i = 0; i < 3; ++i) {
        dot(kMiddle - 12 + i * 12, 42 - 3 * std::max(0.0, std::sin(time_ * 6 - i * 0.9)), 3.2, 0.95);
      }
    } else if (playing_ == "asking") {  // an exclamation mark: it needs a yes or no
      const double y = 36 - 3 * std::max(0.0, std::sin(time_ * 4));
      for (int i = 0; i < 6; ++i) dot(kMiddle, y - i * 3, 3.0, 1);
      dot(kMiddle, y + 11, 3.2, 1);
    }
  }
  POINT from{0, 0}, to{place_.x + static_cast<int>(walk_) - width / 2, place_.y - static_cast<int>((kFloor + kMargin) * scale)};
  SIZE size{width, height};
  BLENDFUNCTION blend{AC_SRC_OVER, 0, 255, AC_SRC_ALPHA};
  ::UpdateLayeredWindow(window_, nullptr, &to, &size, canvas_, &from, 0, &blend, ULW_ALPHA);
  thought_->Follow(place_.x + static_cast<int>(walk_), place_.y - static_cast<int>((kFloor - 44) * scale), scale);
}

void Avatar::FreeCanvas() {
  if (old_) ::SelectObject(canvas_, old_);
  if (bitmap_) ::DeleteObject(bitmap_);
  if (canvas_) ::DeleteDC(canvas_);
  canvas_ = nullptr;
  bitmap_ = nullptr;
  old_ = nullptr;
  pixels_ = nullptr;
}

void Avatar::ShowMenu() {
  const HMENU menu = ::CreatePopupMenu(), sizes = ::CreatePopupMenu();
  const wchar_t* names[] = {L"Small", L"Medium", L"Large"};
  for (UINT i = 0; i < 3; ++i) {
    ::AppendMenuW(sizes, MF_STRING | (std::abs(place_.size - kSizes[i]) < 0.05 ? MF_CHECKED : 0), kSmall + i, names[i]);
  }
  ::AppendMenuW(menu, MF_STRING, kTalk, L"Talk");
  ::AppendMenuW(menu, MF_STRING, kLook, L"What's on my screen?");
  ::AppendMenuW(menu, MF_STRING, kOpen, L"Open 9S");
  ::AppendMenuW(menu, MF_POPUP, reinterpret_cast<UINT_PTR>(sizes), L"Size");
  ::AppendMenuW(menu, MF_SEPARATOR, 0, nullptr);
  ::AppendMenuW(menu, MF_STRING, kHide, L"Hide until I call you");
  ::SetMenuDefaultItem(menu, kTalk, FALSE);
  POINT at;
  ::GetCursorPos(&at);
  ::SetForegroundWindow(window_);  // otherwise the menu stays open when clicking elsewhere
  const int choice = ::TrackPopupMenu(menu, TPM_RETURNCMD | TPM_NONOTIFY | TPM_RIGHTBUTTON, at.x, at.y, 0, window_, nullptr);
  ::DestroyMenu(menu);
  if (choice == kTalk) on_event_("tap", place_);
  if (choice == kLook) on_event_("look", place_);
  if (choice == kOpen) on_event_("open", place_);
  if (choice >= kSmall && choice <= kLarge) {
    place_.size = kSizes[choice - kSmall];
    KeepOnScreen();
    on_event_("place", place_);
  }
  if (choice == kHide) on_event_("hide", place_);  // the app then calls Hide
}

LRESULT CALLBACK Avatar::Procedure(HWND window, UINT message, WPARAM wparam, LPARAM lparam) {
  if (message == WM_NCCREATE) {
    ::SetWindowLongPtrW(window, GWLP_USERDATA,
                        reinterpret_cast<LONG_PTR>(reinterpret_cast<CREATESTRUCTW*>(lparam)->lpCreateParams));
  }
  auto* self = reinterpret_cast<Avatar*>(::GetWindowLongPtrW(window, GWLP_USERDATA));
  if (!self || !self->window_) return ::DefWindowProcW(window, message, wparam, lparam);
  return self->Handle(message, wparam, lparam);
}

LRESULT Avatar::Handle(UINT message, WPARAM wparam, LPARAM lparam) {
  switch (message) {
    case WM_TIMER:
      Step();
      return 0;
    case WM_MOUSEACTIVATE:
      return MA_NOACTIVATE;
    case WM_LBUTTONDOWN: {
      pressed_ = true;
      dragged_ = false;
      POINT at;
      ::GetCursorPos(&at);
      place_.x += static_cast<int>(walk_);  // it stays where it was caught
      walk_ = 0;
      if (ByItself(playing_)) Turn(mood_);
      grabbed_ = {at.x - place_.x, at.y - place_.y};
      ::SetCapture(window_);
      return 0;
    }
    case WM_MOUSEMOVE: {
      if (!pressed_) return 0;
      POINT at;
      ::GetCursorPos(&at);
      const int x = at.x - grabbed_.x, y = at.y - grabbed_.y;
      if (!dragged_ && std::abs(x - place_.x) + std::abs(y - place_.y) < 6) return 0;
      dragged_ = true;
      place_.x = x;
      place_.y = y;
      Paint();
      return 0;
    }
    case WM_LBUTTONUP:
      if (!pressed_) return 0;
      pressed_ = false;
      ::ReleaseCapture();
      if (dragged_) KeepOnScreen();
      on_event_(dragged_ ? "place" : "tap", place_);
      return 0;
    case WM_CAPTURECHANGED:
      pressed_ = false;
      return 0;
    case WM_RBUTTONUP:
      ShowMenu();
      return 0;
    case WM_DISPLAYCHANGE:
      KeepOnScreen();
      return 0;
    case WM_CLOSE:  // Alt+F4 must not remove it without the app knowing
      return 0;
  }
  return ::DefWindowProcW(window_, message, wparam, lparam);
}
