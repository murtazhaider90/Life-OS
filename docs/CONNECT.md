# Connecting your life to it

Each step is done once, from **Connect** in the app. Do them in this order; every one is useful by itself.

| Step | Time | What you get |
|---|---|---|
| Moodle deadlines | 2 min | every deadline, and an alert if one moves |
| Moodle companion | 3 min | lecture files, tutorials and briefs, filed by module and week, checked every three hours |
| Calendars | 2 min each | commitments the plan works around |
| Find study folders | 1 min | OneDrive and local course folders, read as files arrive |
| iPhone app | 10 min | your day, assistant and reminders on the phone |
| Phone use, sleep, Siri | 10 min | reminders when you open Instagram mid-session, sleep analysis, hands-free entry |
| Gmail or iCloud | 3 min | deadlines, meetings and requests picked out of your mail |
| University Outlook | varies | the same, if your university allows it |

## What each can and cannot do

**Moodle.** The companion is a browser extension that uses the sign-in already in Chrome or Edge. It runs while the browser and Life OS are both open. When the university signs you out, it asks you to sign in once. It opens pages one at a time, at most 80 files a run, and ignores forums and grades. It reads the page layout of Moodle 4; if the university changes the theme it may need adjusting.

**iPhone X (iOS 16).** The app is added to the Home Screen from Safari. It needs the laptop to be on; otherwise it shows the last saved day. Notifications need iOS 16.4 or later.

**Phone use.** Apple gives screen-time data only to App Store apps with special permission. Instead, the iPhone's own Shortcuts app reports the apps you pick when they open and close. Apps you don't set up are invisible to Life OS.

**Camera.** Off until you press *Use camera* in a session, and off again when the session ends. A recognition model on the laptop checks one frame every 1.5 seconds and keeps only "phone" or "away" with times. It cannot tell what you are doing on the phone, and can miss a phone held below the desk.

**Sleep.** From iPhone bedtime and wake automations, Apple Health through a Shortcut, what you type, or a guess from device use that you confirm. Without a watch this is time in bed, not measured sleep.

**University mail.** Microsoft requires an app registration, and many universities block unapproved ones. There is no way round that, and Life OS does not try one.

## Apple Health sleep (optional)

In Shortcuts: *Find Health Samples* where Type is Sleep, last 1 day → repeat, collecting `start` and `end` as ISO 8601 dates into a list → *Get Contents of URL*, POST, to `/api/ingest/sleep` with the same Authorization header and JSON `{"samples": [{"start": "...", "end": "..."}]}`. Run it from a daily automation.

## Always on

The laptop has to be running for checks and phone access. A Raspberry Pi could host Life OS instead, but that has not been built or tested.
