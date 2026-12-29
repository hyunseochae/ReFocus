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
//   'q'..'u'  which eyes to draw (DEC-050): q round, r pupil, s pixel, t cat, u ring.
//        Every design shows both faces and follows the four steps of each eye.
//   '?'  who are you — answers one line:
//          REFOCUS-LCD 5 state=<0|1> lids=<a|LR> flip=<0|1> design=<0..4> up=<ms since boot>
//        (lids: a = blinking by itself; LR = following the host, two digits, the step of
//         the left and of the right eye)
// Every other byte is ignored, so a serial monitor that adds CR/LF is fine.
//
// A camera sees a blink for only a frame or two, so a shut eye may be told to open almost
// at once. An eye shuts immediately, stays shut for at least MIN_CLOSED_MS so the blink can
// be seen at all, and then moves to its next step over LID_OPEN_MS, as it does between any
// two open steps.
//
// The orientation and the design are the two things the board remembers: they are kept in
// flash (NVS) and written only when they change, so the picture is the right way up and the
// chosen eyes are there from power-on, before any PC has spoken.
//
// Fail-safe: once a host has identified this board with '?', it is expected to repeat the
// current state every couple of seconds. If an alert or a followed face is
// showing and nothing arrives for HOST_TIMEOUT_MS, the face returns to '0' — a crashed app
// must not leave the red face on or the eyes shut. Bytes typed by hand in a serial monitor
// (no '?') are held without a time limit.
//
// The board never sends anything on its own. Apart from the orientation and the design it
// stores nothing.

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
// 5: eye designs ('q'..'u') and design= in the answer.
static const char ID_LINE[] = "REFOCUS-LCD 5";
static const char PREFS_SPACE[] = "refocus";
static const char PREFS_FLIP[] = "flip";
static const char PREFS_DESIGN[] = "design";
static const char DESIGN_FIRST_BYTE = 'q';
static const uint32_t HOST_TIMEOUT_MS = 10000;

// ---- picture ------------------------------------------------------------------------------
static const int16_t W = 320;
static const int16_t H = 172;
static const uint16_t COLOR_BG = 0x0000;
static const uint16_t COLOR_ALERT = 0xF800;  // red: the alert face of every design
static const uint16_t COLOR_IRIS = 0x0339;   // the pupil design's iris, a deep blue

// The eyes the board can draw. The number is the protocol: 'q' + number, and design= in the
// answer. New designs go at the end.
enum Design : uint8_t {
  DESIGN_ROUND = 0,  // sky-blue rounded blocks — the first design, and the default
  DESIGN_PUPIL = 1,  // white eyeballs with an iris that looks around; lids close over them
  DESIGN_PIXEL = 2,  // green blocks on a coarse grid
  DESIGN_CAT = 3,    // amber almonds with a slit pupil
  DESIGN_RING = 4,   // violet rings with a dot
  DESIGN_COUNT = 5
};
struct Look {
  uint16_t color;  // the eye's own colour on the calm face
  int16_t halfW;   // half its width as usual
  int16_t halfH;   // half its height as usual
  int16_t shutH;   // a closed lid is a thin bar of this height, not nothing
};
static const Look LOOKS[DESIGN_COUNT] = {
    {0x07FF, 42, 52, 10},  // round: 84 x 104
    {0xFFFF, 46, 52, 8},   // pupil
    {0x57E8, 42, 48, 12},  // pixel: 7 x 8 blocks
    {0xFD80, 48, 40, 8},   // cat
    {0xA29F, 44, 52, 10},  // ring
};

static const int16_t ROUND_R = 26;
static const int16_t PIXEL_BLOCK = 12;
static const int16_t PIXEL_ROWS = 8;
static const int16_t PIXEL_COLS = 7;
static const int16_t RING_THICKNESS = 13;
static const int16_t EYE_GAP = 130;  // distance between the two eye centres
static const int16_t EYE_CY = H / 2;

static const uint32_t FRAME_MS = 33;
static const uint32_t BLINK_MS = 190;
static const uint32_t MIN_CLOSED_MS = 120;  // a followed blink is shown at least this long
static const uint32_t LID_OPEN_MS = 100;    // followed lids open over this long; they shut at once
// How open an eye is drawn at each step, as a share of its usual height: shut, narrowed, as usual, wide.
static const float STEP_OPEN[4] = {0.0f, 0.55f, 1.0f, 1.28f};
static const float WIDE_GROW = 0.3f;  // a wide eye also grows sideways by this share of its extra height
static const uint32_t SHAKE_ON_MS = 700;   // shake in bursts, not continuously
static const uint32_t SHAKE_PERIOD_MS = 1100;
static const uint32_t FLASH_MS = 350;
static const int16_t SHAKE_PX = 7;
static const float BROW_DROP = 0.42f;  // how far the frown cuts into an eye at the nose, as a share of its height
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
static uint8_t design = DESIGN_ROUND;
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

// Changes only how the eyes are drawn: the face, the lids and the gaze go on as they were.
static void setDesign(uint8_t next) {
  if (next >= DESIGN_COUNT || next == design) return;  // the usual case: the host repeats what the board has
  design = next;
  prefs.putUChar(PREFS_DESIGN, design);  // flash is written on a real change only
  dirty = true;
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
    } else if (c >= DESIGN_FIRST_BYTE && c < DESIGN_FIRST_BYTE + DESIGN_COUNT) {
      lastHostMs = now;
      setDesign((uint8_t)(c - DESIGN_FIRST_BYTE));
    } else if (c == '?') {
      lastHostMs = now;
      hostManaged = true;
      char lids[3] = {'a', 0, 0};
      if (following) {
        lids[0] = (char)('0' + lid[0].step);
        lids[1] = (char)('0' + lid[1].step);
      }
      Serial.printf("%s state=%u lids=%s flip=%u design=%u up=%lu\n", ID_LINE, (unsigned)face, lids,
                    (unsigned)flipped, (unsigned)design, (unsigned long)now);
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

// One eye of the current design. (cx, cy) is its centre with the gaze already in it.
// open: 0 shut .. 1 as usual .. above 1 wide. side: -1 the left eye on the screen, +1 the
// right one. (gx, gy) is the gaze once more, for the parts that look around inside the eye.
static void drawEye(int16_t cx, int16_t cy, float open, bool alert, int8_t side, int16_t gx, int16_t gy) {
  const Look &look = LOOKS[design];
  const uint16_t color = alert ? COLOR_ALERT : look.color;
  int16_t hw = look.halfW;
  // A wide eye also grows a little sideways, so it reads as bigger and not only taller.
  if (open > 1.0f) hw += (int16_t)lroundf((open - 1.0f) * (float)look.halfW * WIDE_GROW);
  const int16_t hh = (int16_t)lroundf((float)look.halfH * open);  // half the height as drawn
  const int16_t bar = look.shutH;

  if (design == DESIGN_PIXEL) {
    // Whole blocks only, so the lid moves in steps.
    int16_t rows = (int16_t)lroundf((float)PIXEL_ROWS * open);
    if (rows < 1) rows = 1;
    const int16_t cols = PIXEL_COLS + (open > 1.1f ? 1 : 0);
    const int16_t w = cols * PIXEL_BLOCK, h = rows * PIXEL_BLOCK;
    const int16_t x0 = cx - w / 2, y0 = cy - h / 2;
    canvas->fillRect(x0, y0, w, h, color);
    if (rows >= 3) {  // the four corner blocks are left out
      canvas->fillRect(x0, y0, PIXEL_BLOCK, PIXEL_BLOCK, COLOR_BG);
      canvas->fillRect(x0 + w - PIXEL_BLOCK, y0, PIXEL_BLOCK, PIXEL_BLOCK, COLOR_BG);
      canvas->fillRect(x0, y0 + h - PIXEL_BLOCK, PIXEL_BLOCK, PIXEL_BLOCK, COLOR_BG);
      canvas->fillRect(x0 + w - PIXEL_BLOCK, y0 + h - PIXEL_BLOCK, PIXEL_BLOCK, PIXEL_BLOCK, COLOR_BG);
    }
    if (rows >= 6 && !alert) {  // a glint, two blocks square
      canvas->fillRect(x0 + PIXEL_BLOCK, y0 + PIXEL_BLOCK, 2 * PIXEL_BLOCK, 2 * PIXEL_BLOCK, 0xFFFF);
    }
    return;
  }

  if (design == DESIGN_ROUND) {
    int16_t h = 2 * hh;
    if (h < bar) h = bar;
    int16_t r = ROUND_R;
    if (r > h / 2) r = h / 2;
    canvas->fillRoundRect(cx - hw, cy - h / 2, 2 * hw, h, r, color);
    return;
  }

  // The other designs are ellipses, which cannot be drawn a few pixels high: nearly shut is a bar.
  if (2 * hh <= bar + 6) {
    const int16_t reach = hw + (design == DESIGN_CAT ? 8 : 0);
    canvas->fillRoundRect(cx - reach, cy - bar / 2, 2 * reach, bar, bar / 2, color);
    return;
  }

  if (design == DESIGN_PUPIL) {
    // The eyeball keeps its shape and the lids close over it from above and below.
    const int16_t ball = hh > look.halfH ? hh : look.halfH;
    canvas->fillEllipse(cx, cy, hw, ball, color);
    const int16_t px = cx + gx, py = cy + gy;
    if (alert) {
      canvas->fillCircle(px, py, 15, COLOR_BG);
    } else {
      canvas->fillCircle(px, py, 21, COLOR_IRIS);
      canvas->fillCircle(px, py, 11, COLOR_BG);
    }
    canvas->fillCircle(px - 7, py - 8, 5, color);  // the glint
    if (hh < ball) {
      const int16_t x = cx - hw - 1, w = 2 * hw + 3, cut = ball - hh + 1;
      canvas->fillRect(x, cy - ball - 1, w, cut, COLOR_BG);
      canvas->fillRect(x, cy + hh + 1, w, cut, COLOR_BG);
    }
  } else if (design == DESIGN_CAT) {
    canvas->fillEllipse(cx, cy, hw, hh, color);
    // Two points make the almond: the outer corner lifted, the inner one a little lowered.
    const int16_t ty = (int16_t)lroundf((float)hh * 0.62f);
    const int16_t lift = (int16_t)lroundf((float)hh * 0.22f);
    const int16_t outer = cx + side * hw, inner = cx - side * hw;
    canvas->fillTriangle(outer + side * 14, cy - lift, outer - side * 16, cy - ty, outer - side * 16, cy + ty, color);
    canvas->fillTriangle(inner - side * 10, cy + lift / 2, inner + side * 16, cy - ty, inner + side * 16, cy + ty, color);
    // The slit widens with the eye.
    int16_t slitW = (int16_t)lroundf(8.0f + (open - 1.0f) * (open > 1.0f ? 14.0f : 7.0f));
    if (slitW < 3) slitW = 3;
    const int16_t slitH = hh - 5;
    if (slitH >= 4) canvas->fillEllipse(cx + gx, cy, slitW, slitH, COLOR_BG);
  } else {  // DESIGN_RING
    canvas->fillEllipse(cx, cy, hw, hh, color);
    const int16_t inside = hh - RING_THICKNESS;
    if (inside >= 3) {
      canvas->fillEllipse(cx, cy, hw - RING_THICKNESS, inside, COLOR_BG);
      if (inside >= 16) canvas->fillCircle(cx + gx, cy + gy, 8, color);
    }
  }
}

static void render(uint32_t now) {
  canvas->fillScreen(COLOR_BG);
  const int16_t cxL = W / 2 - EYE_GAP / 2;
  const int16_t cxR = W / 2 + EYE_GAP / 2;
  const Look &look = LOOKS[design];

  if (face == FACE_NORMAL) {
    // Ease the gaze toward its target a little on every drawn frame.
    gazeX += (gazeToX - gazeX) * 0.25f;
    gazeY += (gazeToY - gazeY) * 0.25f;
    int16_t dx = (int16_t)lroundf(gazeX), dy = (int16_t)lroundf(gazeY);
    if (design == DESIGN_PIXEL) {  // blocks move by half a block, not by a pixel
      dx = (dx / (PIXEL_BLOCK / 2)) * (PIXEL_BLOCK / 2);
      dy = (dy / (PIXEL_BLOCK / 2)) * (PIXEL_BLOCK / 2);
    }
    float openL = lid[0].now, openR = lid[1].now;
    if (blinking) openL = openR = lidOpen(now);
    drawEye(cxL + dx, EYE_CY + dy, openL, false, -1, dx, dy);
    drawEye(cxR + dx, EYE_CY + dy, openR, false, 1, dx, dy);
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
    drawEye(cxL + shake, cy, 1.0f, true, -1, 0, 0);
    drawEye(cxR + shake, cy, 1.0f, true, 1, 0, 0);
    // Frowning brows: cut a wedge off the top of each eye, deeper toward the nose.
    const int16_t top = cy - look.halfH - 2;
    const int16_t drop = (int16_t)lroundf(2.0f * (float)look.halfH * BROW_DROP);
    const int16_t l0 = cxL + shake - look.halfW - 2, l1 = cxL + shake + look.halfW + 2;
    const int16_t r0 = cxR + shake - look.halfW - 2, r1 = cxR + shake + look.halfW + 2;
    canvas->fillTriangle(l0, top, l1, top, l1, top + drop, COLOR_BG);
    canvas->fillTriangle(r0, top, r1, top, r0, top + drop, COLOR_BG);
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
  design = prefs.getUChar(PREFS_DESIGN, DESIGN_ROUND);
  if (design >= DESIGN_COUNT) design = DESIGN_ROUND;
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
