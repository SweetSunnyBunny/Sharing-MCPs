# Wearable add-ons

Two optional pieces connect a watch to your Anam server. Anam works without
either of them. Both use the same server routes under `/api/wearable/` and the
same `ANAM_API_KEY`.

| | `AnamCompanion` | `AnamClock` |
| --- | --- | --- |
| What it is | An Android phone app | A Fitbit clock face |
| Watches | Any watch that shows the phone's notifications and lets you reply to them | Fitbit Ionic, Versa, Versa Lite and Versa 2 |
| Messages from Anam | Shown as a phone notification, which your watch mirrors | Shown on the clock face's band, with a vibration |
| Sending to Anam | Reply to the notification from the watch, in your own words | Tap the band (or tap the face twice) to send one set message |
| Health readings | None | Heart rate, steps, battery and whether the watch is worn, every five minutes |
| Extra | Can carry the optional text-message line (a second SIM) | Quiet hours for vibration |
| Address and key | Built into the app when you compile it | Typed into the clock face's settings page; no rebuild to change them |

## Which one to use

- **Any Android phone and a watch with notification replies:** use
  `AnamCompanion`. It is the more general one and lets you write real replies.
- **One of the Fitbit watches above, and you want health readings sent to Anam
  or a one-tap message:** use `AnamClock`.
- **Both:** they can run side by side. Each keeps its own place in the outbox,
  so each one receives every message. On a Fitbit watch that also mirrors
  phone notifications, that means each message arrives twice: once as a
  notification and once on the band. Turn off notification forwarding for the
  Anam phone app in the Fitbit app if you only want the band.

Setup steps are in each folder's own README.
