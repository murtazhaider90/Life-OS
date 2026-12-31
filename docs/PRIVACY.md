# Privacy

Everything stays in `data/` on your computer unless you connect a service.

**If you connect an online language model**, a request may send: your message and up to eight recent turns, pictures and text you attach, open task titles and deadlines, the next week's event titles, schedule and deadlines it looks up, up to five related memories, and the course passages used to answer. Emails, quiz results, and sleep, focus and phone use are held back unless you tick them. Grades, meals and training are never sent. The provider's own terms apply, and free plans often allow it to use what you send. A model on this laptop sends nothing anywhere. An online embeddings service receives the text of your course library. Settings shows whether either leaves this computer.

**Phone and camera.** Camera frames are examined in the browser tab and dropped; only "phone" or "away" with times is stored. Phone reports contain an app name and a time. Notifications to your phone pass through Apple encrypted. Tailscale carries traffic between your own devices, encrypted end to end.

**Mail** is read without marking it read. Kept for 60 days: sender, subject, date and the one sentence that needs action. Newsletters leave no subject.

**Passwords and private links** are in Windows Credential Manager, not the database, backups or exports. On systems without one they are in `data/secrets.json`, readable only by you.

**Activity collection** is optional and separate: application name, website host name and idle time. Not collected: window titles, page addresses, keystrokes, clipboard, screenshots, documents. Raw records are deleted after 45 days by default.

**Clipboard** is read only when you press Attach.

**Hands-free listening** is off until you start it and shows “Mic off” in red while it runs. The laptop examines sound one phrase at a time, in memory, and drops it. Speech without the wake name is discarded and not logged. Without the local speech model, Speak uses your browser's service, and Windows voice typing uses Microsoft's; both may be online. Voices marked online send the words being read to their maker.

**Pictures** are single stills you ask for. They are shrunk, stripped of location data, sent to the model you chose, and not saved. **Weather** sends the place name to Open-Meteo.

**Memory** lists what is believed, where it came from and since when. *Forget* deletes the statement, everything it replaced and its log entry; copies remain in existing backups until those are removed. Conversations are not stored; the log of changes keeps what was changed.
