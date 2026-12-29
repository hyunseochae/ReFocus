// ReFocus expression LCD — firmware for the Waveshare ESP32-S3-LCD-1.47B (DECISION DEC-046).
//
// The PC sends single bytes over USB serial (115200 baud, though USB ignores the rate):
//   '0'  normal  — calm sky-blue eyes that blink by themselves every few seconds
//   'A'..'P'  normal, following the user, each eye by itself (DEC-049). The byte is
//        'A' + 4 * left + right, where left / right are the eyes as drawn on the screen and
//        each is a step: 0 shut, 1 narrowed, 2 as usual, 3 wide. No blinking of their own.
//   'o'  the same as both eyes "as usual"   (what protocol 3 hosts send, DEC-047)
//   'c'  the same as both eyes shut
//   '1'  alert   — red angry eyes, shaking, with a flashing frame
//   'n'  upright — the picture reads correctly with the USB connector on the left
//   'f'  flipped — turned 180 degrees, for a board mounted with the connector on the right
//   '?'  who are you — answers one line:
//          REFOCUS-LCD 4 state=<0|1> lids=<a|LR> flip=<0|1> up=<ms since boot>
//        (lids: a = blinking by itself; LR = following the host, two digits, the step of
//         the left and of the right eye)
// Every other byte is ignored, so a serial monitor that adds CR/LF is fine.
//
// A camera sees a blink for only a frame or two, so a shut eye may be told to open almost
// at once. An eye shuts immediately, stays shut for at least MIN_CLOSED_MS so the blink can
// be seen at all, and then moves to its next step over LID_OPEN_MS, as it does between any
// two open steps.
//
// The orientation is the one thing the board remembers: it is kept in flash (NVS) and
// written only when it changes, so the picture is the right way up from power-on, before
// any PC has spoken.
//
// Fail-safe: once a host has identified this board with '?', it is expected to repeat the
// current state every couple of seconds. If an alert or a followed face is
// showing and nothing arrives for HOST_TIMEOUT_MS, the face returns to '0' — a crashed app
// must not leave the red face on or the eyes shut. Bytes typed by hand in a serial monitor
// (no '?') are held without a time limit.
//
// The board never sends anything on its own. Apart from the orientation it stores nothing.

#include <Arduino.h>
#include <Preferences.h>
#include <SPI.h>
#include <Adafruit_GFX.h>
#include <Adafruit_ST7789.h>

// ---- board wiring (fixed on the PCB) ------------------------------------------------------
#ifndef PIN_LCD_BL
#define PIN_LCD_BL 46
#endif
#ifndef LCD_ROTATION
#define LCD_ROTATION 1
#endif
// Radius of the glass's rounded corners, in pixels. No document for this panel states it, so
// it is set by eye: too small and the frame's corners are still cut off, too large and a
// sliver of black shows between the frame and the corner. Erring large is the milder fault.
#ifndef LCD_CORNER_RADIUS
#define LCD_CORNER_RADIUS 46
#endif
static const int8_t PIN_LCD_MOSI = 45;
static const int8_t PIN_LCD_SCLK = 40;
static const int8_t PIN_LCD_CS = 42;
static const int8_t PIN_LCD_DC = 41;
static const int8_t PIN_LCD_RST = 39;

// ---- protocol -----------------------------------------------------------------------------
// 2: orientation ('n' / 'f') and flip= in the answer. 3: followed lids ('o' / 'c') and lids=.
// 4: each eye by itself in four steps ('A'..'P'); lids= reports the two steps.
static const char ID_LINE[] = "REFOCUS-LCD 4";
static const char PREFS_SPACE[] = "refocus";
static const char PREFS_FLIP[] = "flip";
static const uint32_t HOST_TIMEOUT_MS = 10000;

// ---- picture ------------------------------------------------------------------------------
static const int16_t W = 320;
static const int16_t H = 172;
static const uint16_t COLOR_BG = 0x0000;
static const uint16_t COLOR_CALM = 0x07FF;   // sky blue
static const uint16_t COLOR_ALERT = 0xF800;  // red

static const int16_t EYE_W = 84;
static const int16_t EYE_H = 104;
static const int16_t EYE_R = 26;
static const int16_t EYE_GAP = 130;  // distance between the two eye centres
static const int16_t EYE_CY = H / 2;
static const int16_t EYE_MIN_H = 10;  // a closed lid is a thin bar, not nothing

static const uint32_t FRAME_MS = 33;
static const uint32_t BLINK_MS = 190;
static const uint32_t MIN_CLOSED_MS = 120;  // a followed blink is shown at least this long
static const uint32_t LID_OPEN_MS = 100;    // followed lids open over this long; they shut at once
// How open an eye is drawn at each step, as a share of EYE_H: shut, narrowed, as usual, wide.
static const float STEP_OPEN[4] = {0.0f, 0.55f, 1.0f, 1.28f};
static const float WIDE_GROW = 0.3f;  // a wide eye also grows sideways by this share of its extra height
static const uint32_t SHAKE_ON_MS = 700;   // shake in bursts, not continuously
static const uint32_t SHAKE_PERIOD_MS = 1100;
static const uint32_t FLASH_MS = 350;
static const int16_t SHAKE_PX = 7;
static const int16_t BROW_DROP = 44;
static const int16_t FRAME_THICKNESS = 6;
static const int16_t CORNER_RADIUS = LCD_CORNER_RADIUS;

enum FaceState : uint8_t { FACE_NORMAL = 0, FACE_ALERT = 1 };
enum EyeStep : uint8_t { STEP_SHUT = 0, STEP_NARROW = 1, STEP_USUAL = 2, STEP_WIDE = 3 };
// One eye of the normal face while the host moves it.
struct Lid {
  uint8_t step;       // what the host last asked for
  float now;          // as drawn: 0 shut .. 1 as usual .. above 1 wide
  bool holdShut;      // it shut and its minimum showing time is not over
  uint32_t shutAtMs;
};

static Adafruit_ST7789 tft(&SPI, PIN_LCD_CS, PIN_LCD_DC, PIN_LCD_RST);
static GFXcanvas16 *canvas = nullptr;
static Preferences prefs;

static bool flipped = false;  // false: USB connector on the left. true: turned 180 degrees.
static FaceState face = FACE_NORMAL;
static uint32_t faceSinceMs = 0;
static bool hostManaged = false;
static uint32_t lastHostMs = 0;

static bool dirty = true;
static uint32_t lastFrameMs = 0;

static bool blinking = false;
static uint32_t blinkStartMs = 0;
static uint32_t nextBlinkMs = 0;

static float gazeX = 0, gazeY = 0, gazeToX = 0, gazeToY = 0;
static uint32_t nextGazeMs = 0;

// Who moves the lids of the normal face: the board itself (false), or the host.
static bool following = false;
static Lid lid[2] = {{STEP_USUAL, 1.0f, false, 0}, {STEP_USUAL, 1.0f, false, 0}};  // left, right on the screen
static uint32_t lidStepMs = 0;

static void setFace(FaceState next, uint32_t now) {
  if (next == face) return;
  face = next;
  faceSinceMs = now;
  blinking = false;
  nextBlinkMs = now + 1500;
  gazeX = gazeY = gazeToX = gazeToY = 0;
  nextGazeMs = now + 3000;
  // The alert face has its own eyes: whatever the lids were doing ends here.
  following = false;
  for (Lid &l : lid) l = {STEP_USUAL, 1.0f, false, 0};
  dirty = true;
}

// follow = false hands the lids back to the board; the two steps are then not looked at.
static void setEyes(bool follow, uint8_t left, uint8_t right, uint32_t now) {
  if (follow != following) {
    // Taking over or handing back: no blink of the board's own right away.
    nextBlinkMs = now + (uint32_t)random(2500, 5500);
    following = follow;
  }
  const uint8_t want[2] = {left, right};
  for (int i = 0; i < 2; i++) {
    const uint8_t next = follow ? want[i] : (uint8_t)STEP_USUAL;
    if (next == lid[i].step) continue;
    if (next == STEP_SHUT) {
      // A real lid shuts faster than this display draws one frame: no tween on the way down.
      lid[i].shutAtMs = now;
      lid[i].holdShut = true;
      lid[i].now = 0.0f;
      blinking = false;  // the board's own blink gives way
    }
    lid[i].step = next;
    dirty = true;
  }
}

// The panel's two landscape rotations are two apart: 1 <-> 3 (or 0 <-> 2 for a portrait build).
static void applyOrientation() {
  tft.setRotation(flipped ? (LCD_ROTATION ^ 2) : LCD_ROTATION);
  dirty = true;  // every frame repaints the whole screen, so nothing of the old picture stays
}

static void setFlipped(bool next) {
  if (next == flipped) return;  // the usual case: the host repeats what the board already has
  flipped = next;
  prefs.putBool(PREFS_FLIP, flipped);  // flash is written on a real change only
  applyOrientation();
}

static void pollHost(uint32_t now) {
  while (Serial.available() > 0) {
    int c = Serial.read();
    if (c == '0') {
      lastHostMs = now;
      setFace(FACE_NORMAL, now);
      setEyes(false, STEP_USUAL, STEP_USUAL, now);
    } else if (c >= 'A' && c <= 'P') {
      lastHostMs = now;
      setFace(FACE_NORMAL, now);
      const uint8_t code = (uint8_t)(c - 'A');
      setEyes(true, code >> 2, code & 3, now);
    } else if (c == 'o') {
      lastHostMs = now;
      setFace(FACE_NORMAL, now);
      setEyes(true, STEP_USUAL, STEP_USUAL, now);
    } else if (c == 'c') {
      lastHostMs = now;
      setFace(FACE_NORMAL, now);
      setEyes(true, STEP_SHUT, STEP_SHUT, now);
    } else if (c == '1') {
      lastHostMs = now;
      setFace(FACE_ALERT, now);
    } else if (c == 'n') {
      lastHostMs = now;
      setFlipped(false);
    } else if (c == 'f') {
      lastHostMs = now;
      setFlipped(true);
    } else if (c == '?') {
      lastHostMs = now;
      hostManaged = true;
      char lids[3] = {'a', 0, 0};
      if (following) {
        lids[0] = (char)('0' + lid[0].step);
        lids[1] = (char)('0' + lid[1].step);
      }
      Serial.printf("%s state=%u lids=%s flip=%u up=%lu\n", ID_LINE, (unsigned)face, lids, (unsigned)flipped,
                    (unsigned long)now);
    }
  }
  if (hostManaged && (face == FACE_ALERT || following) && now - lastHostMs > HOST_TIMEOUT_MS) {
    hostManaged = false;
    setFace(FACE_NORMAL, now);
    setEyes(false, STEP_USUAL, STEP_USUAL, now);
  }
}

// 1.0 = fully open, falls to ~0 in the middle of a blink and comes back.
static float lidOpen(uint32_t now) {
  if (!blinking) return 1.0f;
  float t = (float)(now - blinkStartMs) / (float)BLINK_MS;
  if (t >= 1.0f) return 1.0f;
  return fabsf(1.0f - 2.0f * t);
}

// Advances blink and gaze. True while something is moving and frames must keep coming.
static bool animate(uint32_t now) {
  if (face == FACE_ALERT) return true;

  bool moving = false;

  // Each lid: shut at once, shown shut for a minimum time, then moved toward its step.
  const float moved = (float)(now - lidStepMs) / (float)LID_OPEN_MS;
  bool atRest = true;  // both eyes drawn as usual
  for (Lid &l : lid) {
    if (l.holdShut && l.step != STEP_SHUT && now - l.shutAtMs >= MIN_CLOSED_MS) l.holdShut = false;
    const bool shut = (l.step == STEP_SHUT) || l.holdShut;
    const float target = shut ? 0.0f : STEP_OPEN[l.step];
    if (shut) {
      if (l.now != 0.0f) {
        l.now = 0.0f;
        dirty = true;
      }
    } else if (l.now != target) {
      const bool up = l.now < target;
      l.now += up ? moved : -moved;
      if (up ? (l.now >= target) : (l.now <= target)) {
        l.now = target;
        dirty = true;  // one last frame with the eye at its step
      } else {
        moving = true;
      }
    }
    if (shut || l.now != 1.0f) atRest = false;
  }
  lidStepMs = now;

  // The board's own blink: only while nobody else is moving the lids.
  const bool own = !following && atRest;
  if (!own) {
    blinking = false;
  } else if (blinking) {
    if (now - blinkStartMs >= BLINK_MS) {
      blinking = false;
      nextBlinkMs = now + (uint32_t)random(2500, 5500);
      dirty = true;  // one last frame with the eyes fully open
    } else {
      moving = true;
    }
  } else if ((int32_t)(now - nextBlinkMs) >= 0) {
    blinking = true;
    blinkStartMs = now;
    moving = true;
  }

  if ((int32_t)(now - nextGazeMs) >= 0) {
    gazeToX = (float)random(-12, 13);
    gazeToY = (float)random(-6, 7);
    nextGazeMs = now + (uint32_t)random(3000, 7000);
  }
  float dx = gazeToX - gazeX, dy = gazeToY - gazeY;
  if (fabsf(dx) > 0.5f || fabsf(dy) > 0.5f) {
    moving = true;
  } else if (gazeX != gazeToX || gazeY != gazeToY) {
    gazeX = gazeToX;
    gazeY = gazeToY;
    dirty = true;
  }
  return moving;
}

static void drawEye(int16_t cx, int16_t cy, float open, uint16_t color) {
  int16_t h = (int16_t)lroundf((float)EYE_H * open);
  if (h < EYE_MIN_H) h = EYE_MIN_H;
  int16_t w = EYE_W;
  // A wide eye also grows a little sideways, so it reads as bigger and not only taller.
  if (open > 1.0f) w += (int16_t)lroundf((open - 1.0f) * (float)EYE_W * WIDE_GROW);
  int16_t r = EYE_R;
  if (r > h / 2) r = h / 2;
  canvas->fillRoundRect(cx - w / 2, cy - h / 2, w, h, r, color);
}

static void render(uint32_t now) {
  canvas->fillScreen(COLOR_BG);
  const int16_t cxL = W / 2 - EYE_GAP / 2;
  const int16_t cxR = W / 2 + EYE_GAP / 2;

  if (face == FACE_NORMAL) {
    // Ease the gaze toward its target a little on every drawn frame.
    gazeX += (gazeToX - gazeX) * 0.25f;
    gazeY += (gazeToY - gazeY) * 0.25f;
    int16_t dx = (int16_t)lroundf(gazeX), dy = (int16_t)lroundf(gazeY);
    float openL = lid[0].now, openR = lid[1].now;
    if (blinking) openL = openR = lidOpen(now);
    drawEye(cxL + dx, EYE_CY + dy, openL, COLOR_CALM);
    drawEye(cxR + dx, EYE_CY + dy, openR, COLOR_CALM);
  } else {
    uint32_t t = now - faceSinceMs;
    int16_t shake = 0;
    if (t % SHAKE_PERIOD_MS < SHAKE_ON_MS) shake = ((t / 45) % 2 == 0) ? SHAKE_PX : -SHAKE_PX;
    if ((t / FLASH_MS) % 2 == 0) {
      // The glass has rounded corners: a square frame loses its four corners. Draw a
      // ring that follows the glass instead — a filled rounded shape with its inside cut out.
      canvas->fillRoundRect(0, 0, W, H, CORNER_RADIUS, COLOR_ALERT);
      canvas->fillRoundRect(FRAME_THICKNESS, FRAME_THICKNESS, W - 2 * FRAME_THICKNESS, H - 2 * FRAME_THICKNESS,
                            CORNER_RADIUS - FRAME_THICKNESS, COLOR_BG);
    }
    const int16_t cy = EYE_CY + 6;
    drawEye(cxL + shake, cy, 1.0f, COLOR_ALERT);
    drawEye(cxR + shake, cy, 1.0f, COLOR_ALERT);
    // Frowning brows: cut a wedge off the top of each eye, deeper toward the nose.
    const int16_t top = cy - EYE_H / 2 - 2;
    const int16_t l0 = cxL + shake - EYE_W / 2 - 2, l1 = cxL + shake + EYE_W / 2 + 2;
    const int16_t r0 = cxR + shake - EYE_W / 2 - 2, r1 = cxR + shake + EYE_W / 2 + 2;
    canvas->fillTriangle(l0, top, l1, top, l1, top + BROW_DROP, COLOR_BG);
    canvas->fillTriangle(r0, top, r1, top, r0, top + BROW_DROP, COLOR_BG);
  }
  tft.drawRGBBitmap(0, 0, canvas->getBuffer(), W, H);
}

void setup() {
  Serial.begin(115200);

  pinMode(PIN_LCD_BL, OUTPUT);
  digitalWrite(PIN_LCD_BL, LOW);  // stay dark until the first picture is on the panel

  SPI.begin(PIN_LCD_SCLK, -1, PIN_LCD_MOSI, PIN_LCD_CS);
  tft.init(172, 320);
  tft.setSPISpeed(40000000);
  prefs.begin(PREFS_SPACE, false);
  flipped = prefs.getBool(PREFS_FLIP, false);
  applyOrientation();
  tft.fillScreen(COLOR_BG);

  canvas = new GFXcanvas16(W, H);
  randomSeed(esp_random());

  uint32_t now = millis();
  faceSinceMs = now;
  nextBlinkMs = now + 2000;
  nextGazeMs = now + 4000;
  if (canvas != nullptr && canvas->getBuffer() != nullptr) render(now);
  digitalWrite(PIN_LCD_BL, HIGH);
  dirty = false;
  lastFrameMs = now;
}

void loop() {
  uint32_t now = millis();
  pollHost(now);
  if (canvas == nullptr || canvas->getBuffer() == nullptr) {
    delay(20);  // no frame buffer: keep answering the host, draw nothing
    return;
  }
  bool moving = animate(now);
  if (dirty || (moving && now - lastFrameMs >= FRAME_MS)) {
    render(now);
    lastFrameMs = now;
    dirty = false;
  }
  delay(2);
}
