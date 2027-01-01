#ifndef RUNNER_AVATAR_H_
#define RUNNER_AVATAR_H_

#include <windows.h>

#include <cstdint>
#include <functional>
#include <map>
#include <memory>
#include <random>
#include <string>
#include <vector>

#include "thought.h"

// The character on the desktop: a small see-through window above all others, which never takes the
// keyboard. Its pictures are <folder>\<mood>_<n>.png, made by tools/make_avatar.py: any mood
// with pictures works. pod_0.png floats beside it, and prop_<mood>_<n>.png is what the pod carries then.
class Avatar {
 public:
  struct Place {
    int x = 0, y = 0;  // the middle of its feet, in screen pixels
    bool known = false;
    double size = 1.0;
  };
  // "tap", "open", "stop", "hide" or "place" (moved or resized).
  using Event = std::function<void(const std::string& name, const Place& place)>;

  explicit Avatar(Event on_event);
  ~Avatar();
  Avatar(const Avatar&) = delete;
  Avatar& operator=(const Avatar&) = delete;

  // False if there are no pictures in the folder.
  bool Show(const std::wstring& folder, const Place& place);
  void Hide();
  // What it is doing until the next call.
  void SetMood(const std::string& mood);
  // Something short, after which it goes back to its mood.
  void Play(const std::string& mood);
  // A notification, in a cloud above its head. False while it isn't on the screen.
  bool Think(const std::wstring& text);
  void SetStep(const std::wstring& step) { thought_->SetStep(step); }
  // Loudness of the microphone, 0 to 1.
  void SetLevel(double level) { level_ = level; }
  // The movement it is making now.
  const std::string& playing() const { return playing_; }

 private:
  struct Picture {
    std::vector<uint32_t> pixels;  // blue, green, red, alpha, with the colours already multiplied by alpha
    RECT used{};                   // the part that isn't empty
  };
  using Poses = std::vector<std::unique_ptr<Picture>>;

  static LRESULT CALLBACK Procedure(HWND window, UINT message, WPARAM wparam, LPARAM lparam);
  LRESULT Handle(UINT message, WPARAM wparam, LPARAM lparam);
  bool Load(const std::wstring& folder);
  void KeepOnScreen();
  void Step();
  void ActByItself();
  void Turn(const std::string& mood);
  void ChangePose(size_t pose, double fade);
  void Paint();
  void DrawFigure(const Picture* picture, double alpha, bool with_pod);
  void Draw(const Picture& picture, double alpha, double across, double up, double tall,
            double aside = 0);
  void ShowMenu();
  double Scale() const;
  void FreeCanvas();

  Event on_event_;
  ULONG_PTR gdiplus_ = 0;
  HWND window_ = nullptr;
  std::unique_ptr<Thought> thought_;
  std::wstring folder_;
  std::map<std::string, Poses> poses_;
  Place place_;

  HDC canvas_ = nullptr;  // what is drawn on, kept between frames
  HBITMAP bitmap_ = nullptr;
  HGDIOBJ old_ = nullptr;
  void* pixels_ = nullptr;
  int width_ = 0, height_ = 0;

  std::string mood_ = "idle";     // what 9S is doing
  std::string playing_ = "idle";  // what is on the screen
  size_t pose_ = 0;
  const Picture* now_ = nullptr;
  const Picture* before_ = nullptr;
  bool pod_now_ = false, pod_before_ = false;
  double time_ = 0, pose_since_ = 0, fade_ = 0, pose_until_ = 0, play_until_ = 0;
  double idle_since_ = 0, pod_aside_ = 0;
  double level_ = 0, loud_ = 0, turned_ = 1, facing_ = 1, next_check_ = 0;
  double next_act_ = 8, act_since_ = 0, act_seconds_ = 0;  // what it does by itself
  double walk_ = 0;  // how far from its place it has strolled, in screen pixels
  std::string last_act_;
  ULONGLONG started_ = 0;
  bool still_ = false;    // animations are turned off in Windows
  std::mt19937 dice_{std::random_device{}()};

  bool pressed_ = false, dragged_ = false;
  POINT grabbed_{};
};

#endif  // RUNNER_AVATAR_H_
