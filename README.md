# Stealth DSA Solver & Meeting AI Copilot (100% Screen-Share Invisible)

Real-time **DSA / LeetCode Master Panel + Live Interview Copilot** for **Google Meet, Zoom, Microsoft Teams, HackerRank, LeetCode, and Online Assessments** on Windows 10/11.

### Key Capabilities
- **🧩 Dedicated User-Friendly DSA & LeetCode Panel (`Ctrl+Shift+D`):**
  - **1-Click Language Picker:** Choose **`C++`**, **`Python`**, **`Java`**, **`JavaScript`**, **`TypeScript`**, or **`Go`** anytime — plus **`🔄 In <Lang>`** to re-solve the active problem in another language instantaneously!
  - **Complete 5-Part DSA Breakdown:** Every solution explains:
    1. **🎯 Intuition & Optimal Approach** (Pattern identification + Brute Force vs Optimal comparison)
    2. **🪜 Step-by-Step Algorithm** (Numbered, crystal-clear logic breakdown)
    3. **💻 Optimal LeetCode-Ready Code** (Syntax-highlighted in your chosen language + 1-click **`📋 Copy Code`**)
    4. **🔍 Step-by-Step Dry Run** (Concrete iteration-by-iteration variable trace)
    5. **⏱️ Exact Time & Space Complexity + Edge Cases**
  - **Google + Official LeetCode Grounding:** Automatically identifies LeetCode problems (even from nameless OA descriptions!), fetches verified optimal approaches & complexities, and combines live Google/Web search with 120B/550B AI models.
  - **English / Hinglish Comfort Toggle (`🗣 English` ↔ `🗣 Hinglish`):** Understand tricky DP, Graph, or Monotonic Stack intuition in seconds!
- **📸 Instant Screen Solve (`Ctrl+Shift+S` or `📸 Screen` button):**
  - Captures your currently open screen **automatically excluding the Stealth Panel** (`WDA_EXCLUDEFROMCAPTURE` — zero hide/flicker!), reads any visible LeetCode/HackerRank coding problem, MCQ, terminal error, or system design prompt using Vision AI + Windows built-in WinRT OCR, logs it on the **Left Questions Pane**, and streams the optimal answer on the **Right Pane**!
  - Type an optional note in the bottom box before clicking **`📸 Screen`** (or pressing `Ctrl+Shift+S`) to include extra instructions (e.g., *"solve in Python O(n)"* or *"explain bug in this snippet"*).
- **💬 Always-Visible Bottom Chat & Custom Context Bar (`Ctrl+Shift+I`):**
  - **Click & Type Anytime:** Click right inside the bottom input box (or press **`Ctrl+Shift+I`**) to type questions, cross-questions, or your own extra instructions (`Enter` to Send, `Shift+Enter` for newline).
  - **`📌 Pin Context`:** Add your own background context (e.g., *your resume/project stack, company name, or coding rules like "include `int main()`" / "no recursion"*) — stays pinned across all Voice, Clipboard, and Chat answers until cleared!
  - **`📋 + Clip`:** Type a quick note/constraint in the box and click **`📋 + Clip`** to solve your copied clipboard problem together with your custom note in 1 click!
- **🧠 MongoDB Atlas + Hybrid Vector-BM25 RAG Memory (`🧠 Local RAG` / `🟢 Mongo RAG` button):**
  - **Resume & Real Projects Grounding:** Paste your Resume text or `.pdf`/`.txt` path inside the stealth **`🧠 RAG`** drawer (or drop `resume.pdf` in the project folder). Behavioral & project questions (*"Tell me about yourself"*, *"How did you scale Redis in your project?"*) answer **100% grounded in YOUR real projects, stack & metrics**!
  - **Meeting Tasks & Cross-PC Cloud Sync:** Add `MONGODB_URI` (`mongodb+srv://...`) in `.env` or directly inside the **`🧠 RAG`** drawer to sync your Resume chunks, Meeting Action Items, Pinned Context, and Past Q&As across all your PCs with `<3ms` Hot-RAM retrieval!
- **💬 Multi-Chat Sessions (`＋ New Chat` / `Ctrl+Shift+N`):**
  - Open unlimited clean chats (`Chat 1`, `Chat 2`, `Chat 3`...) for each new LeetCode question while keeping earlier problems saved in clickable tabs above!
  - Ask multi-turn follow-ups inside any chat (*"Optimize space to O(1)"*, *"Deeper Dry Run"*, *"What to Speak"*).
- **100% Invisible on Full Screen Share:** Uses Windows native `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` + `WS_EX_TOOLWINDOW` — completely invisible in Google Meet / Zoom / Teams / OBS **Entire Screen** share, hidden from Taskbar & `Alt+Tab`.
- **Interviewer Voice Only (Zero Mic Access):** Listens strictly to Windows Speaker/Earphone output (`WASAPI Loopback`).

---

## 1. How to Run

**From WSL Terminal:**
```bash
cd ~/projects/"Presnal Projects"/stealth-meeting-ai
./start.sh
```

**Or directly on Windows:**
Double-click `start.bat` (or run `.\start.bat` in PowerShell).

---

## 2. Panel Controls & Global Shortcuts

| Shortcut | Action |
| :--- | :--- |
| **`Ctrl + Shift + S`** | **📸 Screen Solve** (capture open screen, read problem/MCQ/error & stream best answer) |
| **`Ctrl + Shift + V`** | **Solve Copied DSA / LeetCode Problem** (`Ctrl+C` problem text first, then `Ctrl+Shift+V`) |
| **`Ctrl + Shift + I`** | **Focus Bottom Input Box** to type your own context, question, or follow-up |
| **`Ctrl + Shift + N`** | **＋ Open New Chat Tab** (fresh context for next question) |
| **`Ctrl + Shift + D`** | **Switch between `🧩 DSA Panel` and `🎙 Interview` HUD** |
| **`Ctrl + Shift + Space`** | **Start Listening** → press again to **Stop & Answer** *(or Answer Now in AUTO mode)* |
| **`Ctrl + Shift + H`** | **Hide / Show Panel** instantly |
| **`Ctrl + Shift + ↑` / `↓`** | **Scroll Answer** Up / Down |
| **`Ctrl + Shift + ←` / `→`** | **Decrease / Increase Opacity** |
| **`Ctrl + Shift + G`** | **Toggle Ghost Click-Through Lock** |
| **`Ctrl + Shift + Q`** *(or **`Alt + Q`**)* | **Close & Quit** immediately |
