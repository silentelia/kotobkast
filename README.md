# KotobKast 1.5.7 — كتب كاست

**English** · [العربية](#بالعربي)

KotobKast makes a **podcast dialogue** out of a written script: you write the
conversation line by line, pick up to four voices, and it renders the whole thing
as one audio file on top of **VoiceTut-TTS**.

- **Made by Instinct AI Agent.**
- **Written in Python** (Python 3 + Qt / PySide6).
- **Built on VoiceTut.** Every word is synthesized by the VoiceTut engine, which
  KotobKast depends on. Any pronunciation mistake in the audio comes from that
  engine, not from KotobKast.
- **Linux (Ubuntu) only.** It is made and tested on Ubuntu. Windows and macOS are
  untested: no Windows or Mac machine was available to test them.

## Screenshots

![The KotobKast main window](screenshots/main-window.png)

*The main window: pick the voices, write the script, press start.*

## Download

| | |
|---|---|
| Ubuntu package (.deb) | [kotobkast_1.5.7_all.deb](https://github.com/silentelia/kotobkast/releases/download/v1.5.7/kotobkast_1.5.7_all.deb) |
| Source code | [kotobkast-1.5.7-source.tar.gz](https://github.com/silentelia/kotobkast/releases/download/v1.5.7/kotobkast-1.5.7-source.tar.gz) |

```
sudo apt install ./kotobkast_1.5.7_all.deb
```

VoiceTut-TTS is not included; it is installed separately. The app finds it on its
own, see [Finding VoiceTut](#finding-voicetut).

## Using it

Write the script with one line per turn:

```
سارة: أهلاً بيكم يا جماعة.
أحمد: أهلاً بيكي يا سارة وبكل المستمعين.
```

Pick two voices, press start, and you get a single MP3 at 192 kbps with a short
configurable gap between turns.

## Finding VoiceTut

The app looks for VoiceTut by itself at startup, in this order:

1. **audio.cpp** on `http://127.0.0.1:8080`. A port that answers `/health` is not
   enough: it is only accepted when `/v1/models` returns a list of models, and the
   model id is taken from there.
2. **The pip package** `voicetut-tts`, by trying interpreters in order: the one
   saved in Settings, the app's own, `python3`/`python` on PATH, the usual venv
   and conda locations (including `~/*/.venv/bin/python` and
   `~/VoiceTuT-TTS/.venv/bin/python`), and the interpreter named in the `voicetut`
   launcher's shebang. The first one that can `import voicetut_tts` wins.
3. Nothing found: the badge turns red, a banner lists the two install commands,
   and a "جرّب تاني" button re-runs the search. The script box still works.

The badge shows what was found and on what device, e.g. `VoiceTut 0.2.0 · NVIDIA
GeForce RTX 4060 GPU` or `VoiceTut 0.2.0 · CPU`. The device comes from
`torch.cuda.is_available()` inside the VoiceTut environment; nothing is assumed.

Settings (the الإعدادات button) holds two optional fields: the path to the Python
interpreter that has VoiceTut, and a voice folder for the audio.cpp route. Leave
them empty if detection already works; the placeholders show the default
locations a VoiceTut install lands in (`~/VoiceTuT-TTS/.venv/bin/python` and
`~/VoiceTuT-TTS/reference_speakers`).

## How it renders

The window never imports torch. Each job starts a worker process
(`worker.py`) with the chosen interpreter, which loads the model once and
receives one JSON line per turn, so a crash or an out-of-memory kills only the
worker, and cancel is real. On the audio.cpp route there is no worker: one HTTP
request per turn.

Per turn the worker splits the text with VoiceTut's own planner when the installed
version has one (blank lines and ellipses become real pauses), writes the audio
incrementally, and reports characters done, so the progress bar and the remaining
minutes are measured rather than guessed.

The WAVs are joined with silence, then encoded with ffmpeg to MP3 at 192 kbps,
44.1 kHz.

## Script rules

- `Name: text` starts a turn. Both `:` and `：` work.
- A line without a colon continues the previous turn (what wrapped lines pasted
  from a PDF look like).
- A blank line becomes a pause inside the current turn.
- Names go through an alias table: `ساره`, `سارة`, `Sara` and `Sarah` all reach the
  same voice; same for `محمد`/`Mohammed`/`Mohamed`, `علي`/`Ali`/`Aly`, and the rest.
- Punctuation and quote marks stuck to a name by PDF extraction (`«رامي«`,
  `(رامي)`, `"Ramy"`) are stripped before the name is matched, and before the
  suggestion is looked up.
- An unknown name, a third voice, or text before the first speaker line blocks the
  render and is listed with line numbers and a suggested name. Nothing is
  synthesized until it is fixed.
- Two extraction problems get their own message instead of a name suggestion,
  because neither is a typo: a line whose long text sits before the colon with a
  short tail after it (the PDF put the name at the end), and a document whose
  names only match when read back to front (the whole page came out reversed).

Loading `.txt` (UTF-8, cp1256 fallback) and `.pdf` (text layer only). For PDFs the
app extracts three ways: pypdf, pypdf in layout mode, and `pdftotext` when poppler
is installed. It keeps the one with the most usable speaker lines, then the one
with the fewest words still written the way the page draws them rather than the
way they read, then poppler, whose spacing is the most faithful.

Two artifacts are repaired after that, because a word processor's PDF produces
both:

- A lam-alef ligature can be mapped in drawing order, so «علاقتنا» arrives as
  «عالقتنا», «الكلام» as «الكالم» and «أهلاً» as «أهالً». Three of those are fixed
  on sight, because «األ» / «اإل» / «اآل» are not spellings Arabic uses. The rest
  are fixed against evidence: ghostscript (when installed) hands back the same
  page with each ligature still one glyph, so its words say which spelling is
  real, and pypdf's text is used the same way when it has any. A word is only
  changed when the swapped form is found there.
- The name can come out at the end of the line, because the writer stored the
  name and the speech as separate pieces: «تمام يا رامي، هنبدأ بإيه النهاردة؟
  ):سارة(». A line whose piece before the last colon is a whole sentence and
  whose piece after it is a word or two is rotated back, and the app says how
  many lines it rotated.

A number glued to an Arabic word («2024وعندنا») gets its space back.

A PDF usually starts with a title and a duration line above the script, and those
lines used to block the render as unknown names. Lines above the first line whose
name is a voice the app knows are dropped on load, and the app says how many it
dropped. Scanned PDFs and PDFs that extract in the wrong letter order are called
out instead of being rendered.

## Window

- From one to four voices, in four pickers. One is enough for a monologue; the
  rest are optional and each wakes up when the picker before it has a voice, and
  clearing a picker empties the ones after it. A voice chosen in one picker disappears from the
  others, so the same voice cannot be picked twice, and clearing a picker gives
  its voice back. Choices are remembered between runs.
- Any slot can be a cloned voice: pick «صوت مستنسخ» in that picker, choose an
  audio file, and optionally paste the words spoken in it (the transcript makes
  cloning more accurate). The transcript is a multi-line box, so a whole
  paragraph fits. The clone answers in the script to its slot number, so
  a clone in the second picker is written `صوت2: ...`, and `voice2: ...`,
  `صوت 2: ...`, `صوت٢: ...` and the audio file's own name work too. The hint under
  the file shows the exact name to type. Cloning runs on the pip route; the
  audio.cpp route refuses a cloned voice with a clear message.
- A script may use at most four different speakers; a fifth is refused with one
  plain sentence instead of a complaint per line.
- Dark or light theme, remembered between runs, toggled from the header.
- «مثال» fills the box with an example that matches the voices chosen right now:
  one line per chosen voice, labelled with that voice's name, so one voice gives a
  single line, two give an exchange, and four give four lines. A cloned slot is
  labelled by its number («صوت2»). With nothing chosen it drops in the plain
  two-voice example.
- Above the script box sits the «شكّل» row from VoiceTut: فتحة، ضمة، كسرة، سكون،
  شدة، وتنوين فتح وضم وكسر, each drawn on a dotted circle, plus «امسح التشكيل».
  A mark goes on the letter before the caret; a vowel replaces the one already
  there, the shadda goes on and off, and «امسح التشكيل» takes the marks off the
  selection, or off the whole script when nothing is selected.
- The script box has its own direction (`عربي RTL` / `إنجليزي LTR`) and alignment
  (`يمين` / `شمال`), two separate switches above the box, so English text can sit
  on the right if that is how it should read. Both are remembered; the parse
  strip and the warnings dialog follow them. The parser does not care: `Name:`
  lines are read the same way in either direction.
- A language picker next to the generation controls sends `arz` (عامية مصرية, the
  default) or `en` to the backend, on both routes. It is remembered, and it is
  disabled with a tooltip when the connected backend cannot take it. Normalizing
  is Arabic-only, so the checkbox is disabled while English is selected.
- A play button under the output path plays the finished file inside the app
  (play and stop, with the position). It uses QtMultimedia when that module is
  installed and ffplay otherwise, so it needs nothing beyond the ffmpeg the
  package already depends on; the app reports which one it is using.
- Generation controls, collapsed behind "إعدادات التوليد": speed, quality
  (num_step), guidance, and a "تطبيع النص" checkbox. Defaults 1.0 / 32 / 2.0 and
  normalization on, remembered, applied to the next render. They map to `speed`,
  `num_step`, `guidance_scale`, `normalize` on the pip route and to `speed`,
  `num_inference_steps`, `guidance_scale` on the audio.cpp route. A control the
  connected backend cannot take is disabled, not silently ignored.
- Text normalization: on, numbers, times, dates, currencies and abbreviations
  are spoken as words ("3:30" becomes "تلاتة ونص"). On the pip route the flag
  goes to VoiceTut's own `synthesize(normalize=...)`. audio.cpp has no
  normalizer of its own, so for that route the app runs VoiceTut's
  `ArabicNormalizer` in a worker from the venv that has it, before sending the
  text; if no such environment exists, the checkbox is disabled rather than
  quietly doing nothing. Turn it off when the script is already written out in
  words.

## Running

```
kotobkast                    # installed
python3 -m kotobkast         # from the source tree, with app/ on PYTHONPATH
```

`--mock` swaps in a test tone backend; only the automated checks use it.

## Build and check

```
./build_deb.sh                                        # build/kotobkast_<version>_all.deb
QT_QPA_PLATFORM=offscreen python3 tests/selftest.py   # headless checks
```

Install with `sudo apt install ./build/kotobkast_<version>_all.deb`.

The checks cover: detection (a non-audio.cpp service on the port is refused, a
real one is picked up), the pip worker handshake against the real package, the
parser on the sample script, the unknown-name and third-voice blocking, a full
render through the mock backend, and a full render through a stub audio.cpp
server. The MP3s are verified with ffprobe (codec, 192 kbps, duration) and decoded
once with ffmpeg.

## Layout

```
app/kotobkast/main.py      entry point
app/kotobkast/ui.py        window, settings, threads, progress, cancel
app/kotobkast/backends.py  detection + pip / audio.cpp / mock backends
app/kotobkast/worker.py    runs inside the VoiceTut environment
app/kotobkast/parse.py     "Name: text" parsing, aliases, blocking
app/kotobkast/audio.py     join + MP3 encode (stdlib wave + ffmpeg)
app/kotobkast/player.py    playback: QtMultimedia, else ffplay
app/kotobkast/fileload.py  txt/pdf loading
packaging/                 desktop entry, icon, debian control
tests/selftest.py          headless checks
```

## License

KotobKast is free software under the **GNU General Public License, version 3
(GPL-3.0)**: anyone may download it, use it, study it, change it and share it,
including modified versions, as long as the same licence is kept. The full text
is in [LICENSE](LICENSE).

Copyright 2026 Silent Elia <neocairoan@gmail.com>.

KotobKast is a desktop front end. The speech model (VoiceTut-TTS, Apache-2.0, by
Mohammed Aly) and the audio.cpp runtime are installed separately and are not
distributed here.

---

<div dir="rtl">

## بالعربي

**كتب كاست** تطبيق سطح مكتب وظيفته أنه يحوّل سكريبت مكتوب إلى **حوار بودكاست**
صوتي في ملف واحد، اعتمادًا على محرك **VoiceTut-TTS**: تكتب الحوار سطرًا لكل متحدث،
تختار حتى أربعة أصوات، والتطبيق يولّد الحوار كله بصوت مسموع.

- **مَن صنعه:** Instinct AI Agent.
- **لغة البرمجة:** بايثون (Python 3 مع واجهة Qt / PySide6).
- **الاعتماد على VoiceTut:** كل الكلام يتم توليده بواسطة محرك VoiceTut، والتطبيق
  يعتمد عليه بالكامل. لذلك أي خطأ في النطق في الصوت المسموع يكون راجعًا إلى محرك
  VoiceTut، وليس إلى كتب كاست.
- **نظام التشغيل:** البرنامج معمول ليعمل على **لينكس أوبونتو**، وهو مبني ومختبَر
  على أوبونتو فقط. ويندوز وماك لم يتم اختبارهما، لأنه لم يكن هناك جهاز ويندوز أو
  ماك متاح للتجربة.

## صور من البرنامج

![الواجهة الرئيسية لكتب كاست](screenshots/main-window.png)

*الواجهة الرئيسية: اختيار الأصوات، كتابة السكريبت، وملف الناتج.*

## التحميل

| | |
|---|---|
| حزمة أوبونتو (.deb) | [kotobkast_1.5.7_all.deb](https://github.com/silentelia/kotobkast/releases/download/v1.5.7/kotobkast_1.5.7_all.deb) |
| الكود المصدري | [kotobkast-1.5.7-source.tar.gz](https://github.com/silentelia/kotobkast/releases/download/v1.5.7/kotobkast-1.5.7-source.tar.gz) |

طريقة التركيب:

```
sudo apt install ./kotobkast_1.5.7_all.deb
```

محرك VoiceTut-TTS غير مضمَّن في الحزمة، ويُثبَّت بشكل منفصل. البرنامج يبحث عنه
بنفسه عند التشغيل، والتفاصيل في القسم الإنجليزي أعلاه (Finding VoiceTut).

## طريقة الاستخدام باختصار

- اكتب الحوار في المربع، سطرًا لكل متحدث، بهذا الشكل: `سارة: أهلاً بيكم يا جماعة.`
- اختر الأصوات من القوائم (من صوت واحد إلى أربعة)، وأي خانة يمكن أن تكون
  **صوتًا مستنسخًا** من مقطع صوتي قصير.
- اضغط زر التوليد، فتحصل على ملف MP3 واحد بجودة 192 كيلوبت/ثانية.
- السطور التي بدون نقطتين تُكمِل السطر السابق، والسطر الفارغ يصبح وقفة.
- لو فيه اسم غير معروف أو أكثر من أربعة متحدثين، البرنامج يوقف التوليد ويقول لك
  رقم السطر والاسم المقترح.
- تحميل السكريبت من ملف `.txt` أو `.pdf`، مع إصلاح مشاكل استخراج النص العربي من
  ملفات الـ PDF تلقائيًا.
- فيه صف تشكيل كامل (فتحة، ضمة، كسرة، سكون، شدة، تنوين)، وتحكم في اتجاه النص
  ومحاذاته، واختيار لغة النطق (عامية مصرية أو إنجليزي)، وتطبيع النص، ومشغّل صوت
  داخل البرنامج.

الشروح التفصيلية لكل ميزة موجودة في الجزء الإنجليزي فوق.

</div>
