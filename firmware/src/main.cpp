// ReFocus expression LCD — firmware for the Waveshare ESP32-S3-LCD-1.47B (DECISION DEC-046).
//
// The PC sends single bytes over USB serial (115200 baud, though USB ignores the rate):
//   '0'  normal  — calm sky-blue eyes that blink by themselves every few seconds
//   'o'  normal, following the user: eyes open, no blinking of their own
//   'c'  normal, following the user: eyes closed for as long as the user's are (DEC-047)
//   '1'  alert   — red angry eyes, shaking, with a flashing frame
//   'n'  upright — the picture reads correctly with the USB connector on the left
//   'f'  flipped — turned 180 degrees, for a board mounted with the connector on the right
//   '?'  who are you — answers one line:
//          REFOCUS-LCD 3 state=<0|1> lids=<a|o|c> flip=<0|1> up=<ms since boot>
//        (lids: a = blinking by itself, o / c = following the host)
// Every other byte is ignored, so a serial monitor that adds CR/LF is fine.
//
// A camera sees a blink for only a frame or two, so 'c' may be followed by 'o' almost at
// once. The eyes shut immediately, stay shut for at least MIN_CLOSED_MS so the blink can be
// seen at all, and then open over LID_OPEN_MS.
//
// The orientation is the one thing the board remembers: it is kept in flash (NVS) and
// written only when it changes, so the picture is the right way up from power-on, before
// any PC has spoken.
//
// Fail-safe: once a host has identified this board with '?', it is expected to repeat the
// current state every couple of seconds. If an alert or a followed face ('o' / 'c') is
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
static const char ID_LINE[] = "REFOCUS-LCD 3";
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
static const uint32_t SHAKE_ON_MS = 700;   // shake in bursts, not continuously
static const uint32_t SHAKE_PERIOD_MS = 1100;
static const uint32_t FLASH_MS = 350;
static const int16_t SHAKE_PX = 7;
static const int16_t BROW_DROP = 44;
static const int16_t FRAME_THICKNESS = 6;
static const int16_t CORNER_RADIUS = LCD_CORNER_RADIUS;

enum FaceState : uint8_t { FACE_NORMAL = 0, FACE_ALERT = 1 };
// Who moves the lids of the normal face: the board itself, or the host ('o' / 'c').
enum Lids : uint8_t { LIDS_AUTO = 0, LIDS_OPEN = 1, LIDS_CLOSED = 2 };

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

static Lids lids = LIDS_AUTO;
static float lidNow = 1.0f;       // followed lids as drawn: 1 open .. 0 shut
static bool holdClosed = false;   // a 'c' was seen and its minimum showing time is not over
static uint32_t closedAtMs = 0;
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
  lids = LIDS_AUTO;
  lidNow = 1.0f;
  holdClosed = false;
  dirty = true;
}

static void setLids(Lids next, uint32_t now) {
  if (next == lids) return;
  if (next == LIDS_CLOSED) {
    // A real lid shuts faster than this display draws one frame: no tween on the way down.
    closedAtMs = now;
    holdClosed = true;
    lidNow = 0.0f;
    blinking = false;  // the board's own blink gives way
    dirty = true;
  } else if (lids == LIDS_AUTO || next == LIDS_AUTO) {
    // Taking over or handing back with the eyes open: no blink of the board's own right away.
    nextBlinkMs = now + (uint32_t)random(2500, 5500);
  }
  lids = next;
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
      setLids(LIDS_AUTO, now);
    } else if (c == 'o') {
      lastHostMs = now;
      setFace(FACE_NORMAL, now);
      setLids(LIDS_OPEN, now);
    } else if (c == 'c') {
      lastHostMs = now;
      setFace(FACE_NORMAL, now);
      setLids(LIDS_CLOSED, now);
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
      Serial.printf("%s state=%u lids=%c flip=%u up=%lu\n", ID_LINE, (unsigned)face, "aoc"[lids], (unsigned)flipped,
                    (unsigned long)now);
    }
  }
  if (hostManaged && (face == FACE_ALERT || lids != LIDS_AUTO) && now - lastHostMs > HOST_TIMEOUT_MS) {
    hostManaged = false;
    setFace(FACE_NORMAL, now);
    setLids(LIDS_AUTO, now);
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

  // Lids that follow the host: shut at once, shown shut for a minimum time, then opened.
  if (holdClosed && lids != LIDS_CLOSED && now - closedAtMs >= MIN_CLOSED_MS) holdClosed = false;
  const bool shut = (lids == LIDS_CLOSED) || holdClosed;
  if (shut) {
    if (lidNow != 0.0f) {
      lidNow = 0.0f;
      dirty = true;
    }
  } else if (lidNow < 1.0f) {
    lidNow += (float)(now - lidStepMs) / (float)LID_OPEN_MS;
    if (lidNow >= 1.0f) {
      lidNow = 1.0f;
      dirty = true;  // one last frame with the eyes fully open
    } else {
      moving = true;
    }
  }
  lidStepMs = now;

  // The board's own blink: only while nobody else is moving the lids.
  const bool own = (lids == LIDS_AUTO) && !shut && lidNow >= 1.0f;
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
  int16_t r = EYE_R;
  if (r > h / 2) r = h / 2;
  canvas->fillRoundRect(cx - EYE_W / 2, cy - h / 2, EYE_W, h, r, color);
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
    float open = blinking ? lidOpen(now) : lidNow;
    drawEye(cxL + dx, EYE_CY + dy, open, COLOR_CALM);
    drawEye(cxR + dx, EYE_CY + dy, open, COLOR_CALM);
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
