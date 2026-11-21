/*
 * Anam Clock: the watch half.
 *
 * Shows the time, the date, heart rate, steps and battery, and turns the lower
 * band of the face into a two-way message strip: tap it to send a short message
 * to your Anam server, and it lights up with the reply when one comes back.
 *
 * Every five minutes, with the screen on or dark, the watch also reads heart
 * rate, battery, steps and whether it is being worn, and hands them to the phone
 * (companion/index.js), which sends them to your own Anam server.
 *
 * Every sensor is wrapped in its own guard. A clock face must never crash,
 * because a crashed clock face cannot even show the time. A missing permission
 * or a sensor the watch does not have leaves a blank label instead.
 */

import clock from "clock";
import document from "document";
import { preferences } from "user-settings";
import { HeartRateSensor } from "heart-rate";
import { BodyPresenceSensor } from "body-presence";
import { today } from "user-activity";
import { battery } from "power";
import { me as appbit } from "appbit";
import { peerSocket } from "messaging";
import { display } from "display";
import { vibration } from "haptics";

// ── quiet hours ────────────────────────────────────────────────────────────
//
// During quiet hours the watch does not vibrate. Messages still arrive and
// still show on the band; only the buzz is held back. Reading heart rate is
// silent, so the five-minute readings carry on during quiet hours too.
//
// To change them, edit these three numbers (24-hour clock, whole hours) and
// rebuild. Quiet hours run from QUIET_START_HOUR until the end hour the next
// morning. Saturday and Sunday mornings use the weekend end hour, so it can be later.
// To turn quiet hours off, set QUIET_START_HOUR to 24 and both end hours to 0.
const QUIET_START_HOUR = 22;       // quiet from 22:00
const QUIET_END_HOUR_WEEKDAY = 8;  // until 08:00 Monday to Friday
const QUIET_END_HOUR_WEEKEND = 8;  // until 08:00 Saturday and Sunday

const timeLabel = document.getElementById("timeLabel");
const dateLabel = document.getElementById("dateLabel");
const hrLabel = document.getElementById("hrLabel");
const battLabel = document.getElementById("battLabel");
const stepsLabel = document.getElementById("stepsLabel");
const reachZone = document.getElementById("reachZone");
const reachLabel = document.getElementById("reachLabel");
// Covers the whole 300x300 face, above the background image. See index.gui.
const tapCatcher = document.getElementById("tapCatcher");

const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

// What the band says at rest.
const BAND_IDLE = "tap to reach out";
// Near-black on purpose. The background image has a darker band baked in
// exactly here, so at rest the strip is quiet. Every other state below uses a
// brighter fill, so the band only lights up when something is happening.
const BAND_IDLE_COLOR = "#0B0F16";

const COLOR_SENDING = "#2D4A63";
const COLOR_SENT = "#3C6E8F";
const COLOR_FAILED = "#8A3A3A";
const COLOR_ARMED = "#24384D";
const COLOR_INCOMING = "#2F5D7C";

const BATTERY_COLOR = "#C9D3E0";
const BATTERY_LOW_COLOR = "#E8737F";

// How often readings are sent, in minutes. Five is a balance: often enough to
// follow a night, rare enough that the optical sensor is idle most of the time
// and the battery lasts.
const VITALS_EVERY_MIN = 5;
// How long the heart rate sensor is woken for when the screen is dark.
const SAMPLE_MS = 8000;

// How long the phone waits between reply checks while the screen is on.
const POLL_MIN_MS = 30000;

function pad(n) {
  return n < 10 ? "0" + n : "" + n;
}

function safe(fn) {
  try { fn(); } catch (err) { console.log("Anam: " + err); }
}

function inQuietHours(now) {
  const h = now.getHours();
  const weekend = now.getDay() === 0 || now.getDay() === 6;
  if (h >= QUIET_START_HOUR) return true;
  return h < (weekend ? QUIET_END_HOUR_WEEKEND : QUIET_END_HOUR_WEEKDAY);
}

function buzz(pattern) {
  if (inQuietHours(new Date())) return;
  safe(function () { vibration.start(pattern); });
}

// ── sensors, declared here so the five-minute readings can reach them ─────
let hrm = null;
let bps = null;
let onWrist = true;
let lastHr = null;
let sampling = false;

// ── the clock ─────────────────────────────────────────────────────────────
clock.granularity = "minutes";

let tickCount = 0;

clock.ontick = function (evt) {
  const now = evt.date;
  let hours = now.getHours();

  if (preferences.clockDisplay === "12h") {
    hours = hours % 12 || 12;
  } else {
    hours = pad(hours);
  }

  timeLabel.text = hours + ":" + pad(now.getMinutes());
  dateLabel.text = DAYS[now.getDay()] + ", " + MONTHS[now.getMonth()] + " " + now.getDate();

  updateSteps();
  updateBattery();

  // The clock keeps ticking once a minute with the screen dark, so this is
  // what drives the readings overnight.
  tickCount += 1;
  if (tickCount % VITALS_EVERY_MIN === 0) {
    sampleAndSend();
  }
};

// ── steps ─────────────────────────────────────────────────────────────────

// 8,342 is easier to read at a glance than 8342 on a small screen.
function comma(n) {
  const s = "" + n;
  return s.length > 3 ? s.slice(0, s.length - 3) + "," + s.slice(s.length - 3) : s;
}

function stepCount() {
  if (!appbit.permissions.granted("access_activity")) return null;
  return (today.adjusted && today.adjusted.steps) || 0;
}

function updateSteps() {
  safe(function () {
    const n = stepCount();
    stepsLabel.text = n === null ? "" : comma(n);
  });
}

// ── battery ───────────────────────────────────────────────────────────────
function updateBattery() {
  safe(function () {
    const pct = Math.floor(battery.chargeLevel);
    battLabel.text = (battery.charging ? "+" : "") + pct + "%";
    // Turn the number red at 15% or less, unless it is already charging.
    battLabel.style.fill = pct <= 15 && !battery.charging ? BATTERY_LOW_COLOR : BATTERY_COLOR;
  });
}

// ── heart rate ────────────────────────────────────────────────────────────
//
// The optical sensor keeps reporting its last reading after the watch is taken
// off (charging, on a table). Without a body presence check the face would show
// a stale number forever and look as if it were still reading. So a heart rate
// is only shown, and only sent, while the watch is actually being worn.
function paintHr() {
  safe(function () {
    if (!hrm) { hrLabel.text = ""; return; }
    if (!onWrist) {
      hrLabel.text = "off wrist";
    } else if (lastHr) {
      hrLabel.text = lastHr + " bpm";
    } else {
      hrLabel.text = "reading...";
    }
  });
}

safe(function () {
  if (!HeartRateSensor || !appbit.permissions.granted("access_heart_rate")) {
    hrLabel.text = "";
    return;
  }

  hrm = new HeartRateSensor({ frequency: 1 });
  hrm.addEventListener("reading", function () {
    lastHr = hrm.heartRate || null;
    paintHr();
  });

  safe(function () {
    if (!BodyPresenceSensor) return;
    bps = new BodyPresenceSensor();
    bps.addEventListener("reading", function () {
      onWrist = bps.present !== false;
      if (!onWrist) lastHr = null;
      paintHr();
    });
    bps.start();
  });

  hrm.start();
  paintHr();
});

// ── readings, sent to the phone ───────────────────────────────────────────
//
// With the screen on, the sensor is already running and the reading goes at
// once. With the screen dark, the sensor is woken for a few seconds, read, put
// back to sleep, and then the reading is sent. The sensor is never left running
// in the dark, which would drain the battery.
function sendVitals(screenOn) {
  if (peerSocket.readyState !== peerSocket.OPEN) return;
  safe(function () {
    peerSocket.send({
      type: "vitals",
      hr: onWrist ? lastHr : null,
      batt: Math.floor(battery.chargeLevel),
      charging: battery.charging,
      steps: stepCount(),
      onWrist: onWrist,
      screenOn: !!screenOn
    });
  });
}

function sampleAndSend() {
  if (sampling) return;

  if (display.on || !hrm) {
    sendVitals(display.on);
    return;
  }

  sampling = true;
  safe(function () { hrm.start(); });
  safe(function () { if (bps) bps.start(); });

  setTimeout(function () {
    sendVitals(false);
    safe(function () { hrm.stop(); });
    safe(function () { if (bps) bps.stop(); });
    sampling = false;
  }, SAMPLE_MS);
}

// ── the band ──────────────────────────────────────────────────────────────
let resetTimer = null;

function setBand(text, fill, holdMs) {
  reachLabel.text = text;
  reachZone.style.fill = fill || BAND_IDLE_COLOR;

  if (resetTimer) {
    clearTimeout(resetTimer);
    resetTimer = null;
  }
  if (text !== BAND_IDLE) {
    resetTimer = setTimeout(function () {
      reachLabel.text = BAND_IDLE;
      reachZone.style.fill = BAND_IDLE_COLOR;
    }, holdMs || 4000);
  }
}

setBand(BAND_IDLE);

// The text of the message is a setting on the phone (the clock face's page in
// the Fitbit app), so the watch only asks the phone to send it.
function sendTap() {
  safe(function () { vibration.start("bump"); });

  if (peerSocket.readyState === peerSocket.OPEN) {
    peerSocket.send({ type: "send" });
    setBand("sending...", COLOR_SENDING);
  } else {
    // The phone is out of range or the companion is not running. Say so
    // plainly rather than looking as if the message went.
    setBand("no phone", COLOR_FAILED);
  }
}

// ── two taps anywhere on the face ─────────────────────────────────────────
//
// The band is a small target, so the whole face is a second way to send.
// It works as arm-then-confirm rather than a quick double-tap, for two reasons.
// A clock face gets brushed by sleeves all day, so one stray tap must never
// send anything. And the armed state says on the band what the next tap will
// do, so the gesture explains itself.
//
// The band itself keeps its single tap.
const ARM_TEXT = "tap again to send";
const ARM_MS = 2500;

let armed = false;
let armTimer = null;

function disarm() {
  armed = false;
  if (armTimer) { clearTimeout(armTimer); armTimer = null; }
}

function arm() {
  armed = true;
  safe(function () { vibration.start("bump"); });
  setBand(ARM_TEXT, COLOR_ARMED, ARM_MS);
  if (armTimer) clearTimeout(armTimer);
  armTimer = setTimeout(function () { armed = false; armTimer = null; }, ARM_MS);
}

tapCatcher.addEventListener("click", function () {
  if (armed) {
    disarm();
    sendTap();
  } else {
    arm();
  }
});

reachZone.addEventListener("click", function () {
  disarm();
  sendTap();
});

// ── replies coming back ───────────────────────────────────────────────────
let lastPoll = 0;

function pollForReplies() {
  const now = Date.now();
  if (now - lastPoll < POLL_MIN_MS) return;
  if (peerSocket.readyState !== peerSocket.OPEN) return;
  lastPoll = now;
  peerSocket.send({ type: "poll" });
}

peerSocket.addEventListener("message", function (evt) {
  const msg = evt.data;
  if (!msg) return;

  if (msg.type === "send-result") {
    if (msg.ok) {
      buzz("nudge");
      setBand("sent", COLOR_SENT);
    } else {
      setBand("not sent", COLOR_FAILED);
    }
    return;
  }

  // A message from the server: vibrate and show it on the band.
  if (msg.type === "incoming" && msg.text) {
    buzz("ring");
    setBand(msg.text, COLOR_INCOMING, 20000);
  }
});

peerSocket.addEventListener("open", function () {
  lastPoll = 0;
  pollForReplies();
  sampleAndSend();
});

// ── wrist raised ──────────────────────────────────────────────────────────
display.addEventListener("change", function () {
  if (display.on) {
    if (!sampling) {
      safe(function () { if (hrm) hrm.start(); });
      safe(function () { if (bps) bps.start(); });
    }
    pollForReplies();
    sendVitals(true);
  } else if (!sampling) {
    safe(function () { if (hrm) hrm.stop(); });
    safe(function () { if (bps) bps.stop(); });
  }
});

// First paint, before the first tick arrives.
updateSteps();
updateBattery();
