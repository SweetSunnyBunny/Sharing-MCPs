/*
 * Anam Clock: the phone half.
 *
 * The watch has no network connection of its own, so every request goes
 * through this companion, which runs inside the Fitbit app on the phone.
 *
 *   watch -> server   POST <address>/api/wearable/reply    (a tap on the band)
 *   server -> watch   GET  <address>/api/wearable/outbox   (replies for the band)
 *   watch -> server   POST <address>/api/wearable/vitals   (the five-minute readings)
 *
 * The server address, the key and the message a tap sends are all set on the
 * clock face's own page in the Fitbit app (settings/index.jsx). Nothing is
 * sent until both the address and the key are filled in.
 *
 * Use an https address that the phone can reach from anywhere, for example
 * through a tunnel. Fitbit only lets a companion use plain http for addresses
 * on the local network, and those stop working as soon as the phone leaves
 * that network.
 */

import { peerSocket } from "messaging";
import { me as companion } from "companion";
import { localStorage } from "local-storage";
import { settingsStorage } from "settings";

// Setting names. These must match the settingsKey values in settings/index.jsx.
const ADDRESS_SETTING = "anam_address";
const KEY_SETTING = "anam_key";
const MESSAGE_SETTING = "tap_message";

// Sent when the message setting is left empty.
const DEFAULT_MESSAGE = "Thinking of you.";

// The device name the server records with each reply and reading. The Anam
// server stores it as a label, and uses this same name as its default for
// readings that arrive without one.
const DEVICE_NAME = "watch";

// The band is small. Longer replies are cut here rather than overflowing the
// screen; the full text is still on the server.
const BAND_CHARS = 70;

// ── reading the settings page ─────────────────────────────────────────────

// A TextInput stores {"name": "<what was typed>"} as a JSON string. Older or
// hand-set values may be a bare JSON string or plain text, so accept those too.
function readSetting(name) {
  const raw = settingsStorage.getItem(name);
  if (!raw) return "";
  try {
    const parsed = JSON.parse(raw);
    if (typeof parsed === "string") return parsed.trim();
    if (parsed && typeof parsed.name === "string") return parsed.name.trim();
    return ""; // valid JSON but nothing usable in it (null, {}, a number)
  } catch (e) {
    // Not JSON: take it as plain text.
  }
  return ("" + raw).trim();
}

function serverAddress() {
  // Drop trailing slashes so the paths below join cleanly.
  return readSetting(ADDRESS_SETTING).replace(/\/+$/, "");
}

function tapMessage() {
  return readSetting(MESSAGE_SETTING) || DEFAULT_MESSAGE;
}

// The address and headers for one request, or null when the address or the
// key is missing. Without both there is no point sending: the request would
// go nowhere or come back 401.
function connection(withJson) {
  const address = serverAddress();
  const key = readSetting(KEY_SETTING);
  if (!address || !key) {
    console.log("Anam: set the Anam address and key in the clock face settings");
    return null;
  }
  const headers = { Authorization: "Bearer " + key };
  if (withJson) headers["Content-Type"] = "application/json";
  return { address: address, headers: headers };
}

// ── delivery cursor ───────────────────────────────────────────────────────
//
// The companion keeps its own position in the server's outbox rather than
// relying on the server's shared cursor, and only moves it forward once a
// message has actually reached the watch. If the watch is out of range when a
// message arrives, the next check fetches it again instead of losing it.
//
// The position belongs to one server, so it is stored together with the
// address it came from. If the address changes, the position starts again.
const CURSOR_KEY = "anam_last_id";
const CURSOR_ADDRESS_KEY = "anam_last_id_address";

// Returns null on a fresh install, meaning there is no position yet. It does
// not start at 0 on purpose: the first check would then replay every message
// ever queued.
function getCursor(address) {
  if (localStorage.getItem(CURSOR_ADDRESS_KEY) !== address) return null;
  const n = parseInt(localStorage.getItem(CURSOR_KEY), 10);
  return isNaN(n) ? null : n;
}

function setCursor(address, n) {
  localStorage.setItem(CURSOR_ADDRESS_KEY, address);
  localStorage.setItem(CURSOR_KEY, "" + n);
}

function sendToWatch(payload) {
  if (peerSocket.readyState === peerSocket.OPEN) {
    peerSocket.send(payload);
    return true;
  }
  return false;
}

// ── a tap on the watch, sent to the server ────────────────────────────────
function deliverTap() {
  const conn = connection(true);
  if (!conn) {
    // The band shows "not sent", which is true.
    sendToWatch({ type: "send-result", ok: false, detail: "not set up" });
    return;
  }
  fetch(conn.address + "/api/wearable/reply", {
    method: "POST",
    headers: conn.headers,
    body: JSON.stringify({ device: DEVICE_NAME, text: tapMessage() })
  })
    .then(function (res) {
      if (res.ok) {
        console.log("Anam: message delivered");
        sendToWatch({ type: "send-result", ok: true });
      } else {
        console.log("Anam: server said " + res.status);
        sendToWatch({ type: "send-result", ok: false, detail: "http " + res.status });
      }
    })
    .catch(function (err) {
      // No signal, a wrong address, or the server is down.
      console.log("Anam: message failed: " + err);
      sendToWatch({ type: "send-result", ok: false, detail: "unreachable" });
    });
}

// ── replies from the server, sent to the watch ────────────────────────────
function checkForReplies() {
  const conn = connection(false);
  if (!conn) return;

  const since = getCursor(conn.address);
  const outbox = conn.address + "/api/wearable/outbox";

  // Fresh install: ask without a position. The server answers from its own
  // cursor, so the watch starts from now instead of replaying old messages.
  const url = since === null ? outbox : outbox + "?since_id=" + since;

  fetch(url, {
    method: "GET",
    headers: conn.headers
  })
    .then(function (res) {
      if (!res.ok) {
        console.log("Anam: outbox said " + res.status);
        return null;
      }
      return res.json();
    })
    .then(function (data) {
      if (!data) return;

      if (!data.messages || data.messages.length === 0) {
        // Nothing waiting. On a fresh install this is where the companion
        // learns the current position, so the next check has one to use.
        if (since === null && typeof data.last_id === "number") {
          setCursor(conn.address, data.last_id);
        }
        return;
      }

      // If several messages queued up, the newest one goes on the band.
      // All of them are still on the server.
      const newest = data.messages[data.messages.length - 1];
      let text = "" + (newest.text || "");
      if (text.length > BAND_CHARS) {
        text = text.slice(0, BAND_CHARS - 1) + "…";
      }

      // Only move the cursor once the message is on the watch.
      if (sendToWatch({ type: "incoming", text: text })) {
        setCursor(conn.address, parseInt(newest.id, 10) || 0);
        console.log("Anam: delivered #" + newest.id + " to the watch");
      } else {
        console.log("Anam: watch out of range, holding #" + newest.id);
      }
    })
    .catch(function (err) {
      console.log("Anam: outbox check failed: " + err);
    });
}

// ── readings from the watch, sent to the server ───────────────────────────
//
// A dropped reading is not worth an error on the watch, so this fails quietly.
function pushVitals(v) {
  const conn = connection(true);
  if (!conn) return;
  fetch(conn.address + "/api/wearable/vitals", {
    method: "POST",
    headers: conn.headers,
    body: JSON.stringify({
      device: DEVICE_NAME,
      heart_rate: v.hr,
      battery: v.batt,
      charging: v.charging,
      steps: v.steps,
      on_wrist: v.onWrist,
      screen_on: v.screenOn
    })
  })
    .then(function (res) {
      if (!res.ok) console.log("Anam: vitals rejected " + res.status);
    })
    .catch(function (err) {
      console.log("Anam: vitals failed: " + err);
    });
}

// ── wiring ────────────────────────────────────────────────────────────────
peerSocket.addEventListener("message", function (evt) {
  const msg = evt.data;
  if (!msg) return;

  if (msg.type === "send") {
    deliverTap();
  } else if (msg.type === "poll") {
    // The wrist was raised. Check for replies.
    checkForReplies();
  } else if (msg.type === "vitals") {
    pushVitals(msg);
  }
});

peerSocket.addEventListener("open", function () {
  console.log("Anam: watch connected");
  checkForReplies();
});

// The background check: with the clock face asleep and the phone in a pocket,
// the companion still wakes on its own and fetches anything waiting.
// Five minutes is the shortest interval Fitbit allows.
companion.wakeInterval = 300000;
companion.addEventListener("wakeinterval", function () {
  console.log("Anam: background check");
  checkForReplies();
});

// As soon as the address or key is changed in the settings page, try it, so
// the clock face is connected before the Fitbit app is even closed.
settingsStorage.addEventListener("change", function (evt) {
  if (evt.key === ADDRESS_SETTING || evt.key === KEY_SETTING) {
    console.log("Anam: connection settings changed");
    checkForReplies();
  }
});

checkForReplies();
