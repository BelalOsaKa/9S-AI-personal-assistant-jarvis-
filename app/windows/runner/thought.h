#ifndef RUNNER_THOUGHT_H_
#define RUNNER_THOUGHT_H_

#include <windows.h>

#include <deque>
#include <functional>
#include <string>

// The thought cloud above the character, with a notification in it. GDI+ must be started.
class Thought {
 public:
  // |on_open| is called for a click on the cloud, but not on its cross. |on_stop|: any click on a step.
  Thought(std::function<void()> on_open, std::function<void()> on_stop);
  ~Thought();
  Thought(const Thought&) = delete;
  Thought& operator=(const Thought&) = delete;

  // Shown after the ones that are still waiting.
  void Add(const std::wstring& text);
  // What 9S is doing in another window, before everything else. Empty when it is done.
  void SetStep(const std::wstring& step);
  void Clear();
  // Call often: keeps the cloud above the head, which is at |x|, |y| on the screen.
  void Follow(int x, int y, double scale);

 private:
  static LRESULT CALLBACK Procedure(HWND window, UINT message, WPARAM wparam, LPARAM lparam);
  void Next();
  void Close();
  void Draw(int head_x, int head_y, double scale, const RECT& screen);

  std::function<void()> on_open_, on_stop_;
  std::wstring step_;
  HWND window_ = nullptr;
  std::deque<std::wstring> texts_;
  int x_ = 0, y_ = 0;  // where the head was for the last picture
  double scale_ = 0;
  bool drawn_ = false;
  RECT cross_{};
  ULONGLONG last_ = 0;
  double seen_ = 0;   // seconds it was shown while someone was at the computer
  double shown_ = 0;  // 0 to 1, while it appears
};

#endif  // RUNNER_THOUGHT_H_
