# Optional Android wearable bridge

This Android phone app relays Anam notifications to a compatible paired watch
and returns inline replies to Anam. It polls the existing `/api/wearable/outbox`
route and sends replies to `/api/wearable/reply`. It is optional; the browser UI
works without it. For a Fitbit clock face that does a similar job and also
sends health readings, see `../AnamClock`; `../README.md` compares the two.

This is an optional Android build, not an installable app-store download. Get
the main Anam UI working first. You need an Android phone running Android 8.0
(API 26) or newer, a paired watch that supports notification replies, and an
authenticated Anam HTTPS address reachable from that phone, for example through
a tunnel. The computer's `127.0.0.1` address will not reach the computer from
your phone. A plain http address on your home network can work too, but only
after you turn on plain http yourself (see "Using a plain http address" below).

## 1. Install the build tools on your Windows computer

1. Install a Windows JDK 17 from [Adoptium](https://adoptium.net/temurin/releases/?version=17).
   Enable its `JAVA_HOME` and PATH options in the installer.
2. Install [Android Studio](https://developer.android.com/studio). Open its SDK
   Manager, install **Android 14 / API 34** and the Android SDK Build-Tools.
   Note the SDK location shown there; a typical location is
   `C:/Users/YourName/AppData/Local/Android/Sdk`.
3. Download the **Gradle 8.9 binary ZIP** from
   [Gradle's releases page](https://gradle.org/releases/) and extract it to
   `C:\Tools\gradle-8.9`. Check that `C:\Tools\gradle-8.9\bin\gradle.bat` exists.
   If you choose another location, substitute that path in the commands below.
4. Open a new PowerShell window in this `AnamCompanion` folder and check:

```powershell
java -version
& 'C:\Tools\gradle-8.9\bin\gradle.bat' --version
```

**Expected result:** Java 17 and Gradle 8.9 are reported. A Gradle wrapper is not
included, so there is no `gradlew` command until you add your own wrapper. The
project itself pins Android Gradle Plugin 8.5.2 and Kotlin 1.9.24.

## 2. Set your server address and key

Your Anam server must have its own `ANAM_API_KEY` configured. Use that same key
here; it is separate from provider API keys and Discord OAuth credentials.

```powershell
if (-not (Test-Path local.properties)) { Copy-Item local.properties.example local.properties }
notepad local.properties
```

The file has five values. Replace the first three:

```properties
sdk.dir=C:/Users/YourName/AppData/Local/Android/Sdk
anamBaseUrl=https://your-own-anam-address.example.com
anamApiKey=YOUR-OWN-ANAM-API-KEY
ownerOwnLine=
packAllowedNumbers=
```

Use the actual SDK directory from step 1, your real reachable HTTPS origin, and
your own key. Use forward slashes in `sdk.dir`. Leave `ownerOwnLine` and
`packAllowedNumbers` empty unless you set up the optional text-message line at
the end of this page. Save and close the file.

## 3. Build the phone application

From this same folder:

```powershell
& 'C:\Tools\gradle-8.9\bin\gradle.bat' :app:assembleDebug
```

The first build downloads dependencies. **Success means** `BUILD SUCCESSFUL`
appears and this file exists:

```text
app/build/outputs/apk/debug/app-debug.apk
```

## 4. Install it on your phone

1. Copy `app-debug.apk` to your own phone using USB or your own file-transfer tool.
2. Open that file on the phone and accept installation of your own build. Android
   may ask you to allow installation from the file manager you are using.
3. Open **Anam** on the phone and grant notification permission.
4. In your watch's companion app, enable notification forwarding for Anam.

## 5. Check both directions

1. In the phone app, tap **Send a test notification**.
2. Confirm the notification appears on the phone and the paired watch.
3. Reply from the watch and check that the reply reaches Anam on your server.

The first notification is a local device test. A successful reply is the check
that the phone can reach and authenticate with your server. Watch reply support
depends on the phone/watch integration.

The app checks the outbox about once a minute, waiting longer between tries
while the server cannot be reached. It keeps its own place in the outbox. On a
fresh install it starts from the server's current position, so it shows only
messages that arrive from then on instead of every message ever queued. The
app starts again on its own after the phone restarts or the app is updated.

## Using a plain http address

The app is built with plain http turned off, because the address and key travel
with every request and https keeps them private. You only need plain http if
your server has no https address and you will use the app only while the phone
is on the same home network, for example `http://192.168.1.20:8790`. Such an
address stops working as soon as the phone leaves that network.

To allow it:

1. Open `app/src/main/AndroidManifest.xml` and change
   `android:usesCleartextTraffic="false"` to `android:usesCleartextTraffic="true"`.
2. Put the http address in `anamBaseUrl` in `local.properties`.
3. Rebuild and install the new APK.

This allows plain http to every address. If you want it for your home server
only, use an Android
[network security configuration](https://developer.android.com/privacy-and-security/security-config)
that names that one address instead.

## Troubleshooting

| What happened | What to check |
| --- | --- |
| Java or Gradle is not found | Reopen PowerShell after installing Java; use the full Gradle path from step 1. |
| SDK location not found | Correct `sdk.dir` in `local.properties`; use forward slashes. |
| API 34 is missing | Install the Android 14/API 34 platform in Android Studio's SDK Manager. |
| Phone receives a notification but watch does not | Enable Anam in your watch app's notification forwarding settings. |
| The app says it can't reach the server | Check your real HTTPS address, phone connectivity and matching `ANAM_API_KEY`. A phone cannot use the computer's localhost address. An http address needs plain http turned on (see above). |
| Address or key changed | Update `local.properties`, rebuild, and install the new APK. Those values are compiled into the app. |

The example package name is `org.example.anam.companion`. Customize it before
distributing your own app. The URL and API key are compiled into your local build;
share the source template, not an APK built with your credentials. This is the
current notification/reply client; it does not require old wake-word models or
speech-recognition AAR files.

## Optional: a text-message line for the companions

The app can also carry real text messages. The companions text allowed contacts
from a second SIM (or eSIM) in the phone, and replies that arrive on that SIM
go back to Anam (`api/pack_sms.py`). Texts that arrive on any other SIM,
including your own line, are never read or forwarded.

Phone numbers are matched by their last ten digits, so this works with North
American numbers (+1 and a ten-digit number) only. The server sends every text
to `+1` followed by those ten digits. Numbers from other countries need changes
in both `api/pack_sms.py` and `PackLine.kt`.

1. Put a second line in the phone and keep your own line as the default.
2. In `local.properties`, set `packAllowedNumbers` to the comma-separated
   numbers the companions may text, for example
   `packAllowedNumbers=+1 212 555 0142,+1 212 555 0167`, and optionally
   `ownerOwnLine` to your own number so the app refuses to use it for the
   companions' texts. On the server, list the same numbers with names in
   `ANAM_SMS_ALLOWED_CONTACTS` in `.env`, written as ten digits, for example
   `{"2125550142": "Sam", "2125550167": "Alex"}`.
3. Rebuild and install, open the app, allow the SMS permissions, tap
   **Choose the SIM for texts** and pick the second SIM.

The server also holds back texts during its quiet hours and limits how many
texts go out in a row without a reply; see the comments at the top of
`api/pack_sms.py`.

App 0.7 and newer can also send one picture per text (MMS); older builds send
a link instead. If a picture cannot be sent, the app sends the link by SMS.
