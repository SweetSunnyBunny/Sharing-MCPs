# Anam Clock: a Fitbit clock face for Anam

Anam Clock is an optional clock face for some older Fitbit watches. It shows
the time, the date, your heart rate, your steps and the battery, and it turns
the lower part of the face into a message band that talks to your own Anam
server:

- Tap the band once to send a short message to Anam.
- Replies queued for the wearable on your Anam server appear on the band,
  and the watch vibrates.
- Every five minutes it sends your heart rate, steps, battery level and
  whether the watch is being worn to your Anam server.

It is optional. Anam works without it. Get the main Anam app working first.

## Which watches

It is built with the Fitbit SDK 4.3 for these watches:

| Build target | Watch |
| --- | --- |
| `higgs` | Fitbit Ionic |
| `meson` | Fitbit Versa |
| `gemini` | Fitbit Versa Lite |
| `mira` | Fitbit Versa 2 |

Newer Fitbit watches (Versa 3, Versa 4, Sense, Sense 2) need a newer SDK and
are not set up here. Fitbit has been winding down its developer tools, so
check that sideloading still works for your account and watch before you
start.

## What you need

- One of the watches above, paired with the Fitbit app on your phone.
- Your Fitbit account. The Fitbit command line tools ask you to sign in with
  it the first time you install.
- On your computer: [Node.js](https://nodejs.org/) and npm, which comes with
  it. The build has been checked with Node.js 22.
- Your Anam server reachable from your phone over **https**, for example
  through a tunnel. Your computer's `127.0.0.1` or a home network address will
  not work once your phone leaves home: Fitbit only allows plain http to
  addresses on the local network.
- The `ANAM_API_KEY` set on your Anam server. The clock face sends it as a
  Bearer key.

## 1. Give your copy its own app id

Every install needs its own `appUUID`. The one in `package.json` is a
placeholder of all zeros and must be replaced before you install it.

Make a fresh one in PowerShell:

```powershell
[guid]::NewGuid().ToString()
```

or on macOS and Linux:

```sh
uuidgen
```

Open `package.json` and put the new value in `"appUUID"`. Keep using the same
value for later builds, so each new build replaces the old one on your watch
and keeps its settings.

## 2. Install the SDK

In a terminal in this `AnamClock` folder:

```sh
npm install
```

This downloads the Fitbit SDK and its command line tools into `node_modules`.

## 3. Build

```sh
npx fitbit-build
```

**Success means** the output ends with your App UUID and a BuildID, and
`build/app.fba` exists.

## 4. Install it on your watch

1. In the Fitbit app on the phone, turn on the **Developer Bridge** (it sits
   in the developer menu of your account settings; the exact place moves
   between app versions).
2. On the watch, open **Settings**, then **Developer Bridge**, and wait until
   it says it is connected.
3. On your computer, in this folder:

   ```sh
   npx fitbit
   ```

   This opens the Fitbit shell and asks you to sign in once. Then type:

   ```text
   connect phone
   connect device
   install
   ```

The clock face appears on the watch. Keep the Fitbit app on your phone
running in the background: the clock face reaches the internet through it.

## 5. Enter your address and key

1. In the Fitbit app on your phone, find **Anam Clock** among your watch's
   clock faces and open its **Settings**.
2. **Anam address**: your server's https address, for example
   `https://anam.example.com`. No path is needed.
3. **Anam key**: the same value as `ANAM_API_KEY` on your server.
4. **Message a tap sends**: optional. If you leave it empty, a tap sends
   "Thinking of you."

The clock face sends nothing at all until both the address and the key are
filled in. You can change them at any time; no rebuild is needed.

## What each tap does

| Where you tap | What happens |
| --- | --- |
| The band, once | Sends your message straight away. The band says `sending...`, then `sent` or `not sent`. |
| Anywhere else on the face, once | Arms the send. The band says `tap again to send` for about two and a half seconds. |
| Anywhere on the face, again while armed | Sends your message. |
| Anywhere, once, then nothing | Nothing is sent. The armed state times out on its own. |

The two-tap rule for the rest of the face is there so a sleeve brushing the
screen never sends anything by accident.

If the band says `no phone`, the watch cannot reach the Fitbit app on your
phone. If it says `not sent`, the phone could not reach your server, or the
address or key is missing or wrong.

## Replies on the band

Your Anam server keeps a small outbox for the wearable
(`POST /api/wearable/send` adds to it). The clock face asks for new messages
when you raise your wrist (at most every 30 seconds) and the phone also checks
on its own every five minutes. The newest message is shown on the band for 20
seconds, cut to 70 characters; the full text stays on your server.

The phone keeps its own place in the outbox and only moves it forward once a
message has reached the watch, so a message that arrives while the watch is out
of range is shown the next time it can be. On a fresh install it starts from
the newest message instead of replaying old ones.

## Quiet hours

The watch does not vibrate from 22:00 until 08:00 the next morning. Weekday and
weekend mornings each have their own end hour, and both start at 08:00. Messages still arrive and still show on the
band during quiet hours; only the vibration is held back. To change the hours,
edit the three `QUIET_` numbers at the top of `app/index.js` and rebuild.

## What it sends, and where

Everything goes only to the Anam address you entered, with your key.

| When | Route | What |
| --- | --- | --- |
| You send a message | `POST /api/wearable/reply` | Your message text and the device name `watch`. |
| You raise your wrist, the watch connects, and every five minutes | `GET /api/wearable/outbox` | Nothing but the outbox position. |
| Every five minutes, and when you raise your wrist | `POST /api/wearable/vitals` | Heart rate, steps today, battery percent, whether it is charging, whether the watch is being worn, whether the screen is on, and the device name. |

The readings are sent with the screen dark too, including overnight. When the
screen is dark the heart rate sensor is woken for about eight seconds, read
and put back to sleep. When the watch is not being worn, no heart rate is sent,
because the sensor would otherwise repeat its last reading. Your server stores
the readings in its own `data` folder.

The device name is always `watch`, whichever watch you use. The
server stores it as a label only.

If you do not want readings sent at all, do not install this clock face; the
Android notification client in `../AnamCompanion` does not send any.

## Changing the background

The background is `resources/bg.png`, a plain dark gradient. To use your own:

1. Make a 300 by 300 pixel PNG.
2. Keep the centre calm and dark enough for light text: the time, date, heart
   rate, battery and steps sit roughly between x 70 and 230 and y 55 and 260.
3. Keep the lower band dark: the message band covers x 14 to 286 and y 186 to
   268, and its text is near-white.
4. Save it as `resources/bg.png` (replace the old one), rebuild and install.

Text colours and positions are in `resources/styles.css`. The band colours for
each state are at the top of `app/index.js`.

## Files

| File | What it is |
| --- | --- |
| `app/index.js` | The watch half: clock, sensors, band and taps. |
| `companion/index.js` | The phone half: all network requests to your server. |
| `settings/index.jsx` | The settings page in the Fitbit app (address, key, message). |
| `resources/index.gui`, `widgets.gui`, `styles.css` | The face layout. |
| `resources/bg.png`, `resources/icon.png` | The background and the app icon. |

## Licence

AGPL-3.0, the same as the rest of this repository. See the `LICENSE` file at
the top of the repository. It is shared freely.
