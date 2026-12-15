# 9S app

The app for Windows, and later Android and Linux, written in Flutter. It shows the shared chat, reminders and
memory of one 9S server (the `nines` folder), and starts that server if it is on the same computer.

| File | |
|---|---|
| `lib/store.dart` | Keeps the app in step with 9S |
| `lib/api.dart` | Talks to the 9S server |
| `lib/brain.dart` | Starts and stops 9S on this computer |
| `lib/shell.dart`, `windows/runner/shell.cpp` | Tray icon, notifications, start with Windows |
| `lib/voice.dart` | A spoken conversation: listen, understand, answer aloud |
| `windows/runner/voice.cpp` | Microphone, speaking and the Ctrl+Alt+9 shortcut |
| `windows/runner/wake_word.cpp` | Hears "9S", on this computer only |
| `windows/runner/endpointer.h` | Notices when you stop talking |
| `windows/test/voice_test.cpp` | Tries the last two on sound files. Not part of the app |
| `lib/chat_page.dart`, `lists.dart`, `settings_page.dart` | The screens |

`flutter test` runs the tests. `flutter build windows` makes the app. It uses no plugins on purpose, so Windows'
Developer Mode isn't needed.
