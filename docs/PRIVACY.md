# Privacy

Everything stays in `data/` on your computer unless you connect a service.

**If you connect an online language model**, a request may send: your message, text you attach, open task titles and deadlines, the next week's event titles, up to five related memories, and the course passages used to answer. It never sends mail, sleep, training, meals, activity, grades or the full memory. An online embeddings service receives the text of your course library. Settings shows whether either leaves this computer.

**Phone and camera.** Camera frames are examined in the browser tab and dropped; only "phone" or "away" with times is stored. Phone reports contain an app name and a time. Notifications to your phone pass through Apple encrypted. Tailscale carries traffic between your own devices, encrypted end to end.

**Mail** is read without marking it read. Kept for 60 days: sender, subject, date and the one sentence that needs action. Newsletters leave no subject.

**Passwords and private links** are in Windows Credential Manager, not the database, backups or exports. On systems without one they are in `data/secrets.json`, readable only by you.

**Activity collection** is optional and separate: application name, website host name and idle time. Not collected: window titles, page addresses, keystrokes, clipboard, screenshots, documents. Raw records are deleted after 45 days by default.

**Clipboard** is read only when you press Attach. **Voice**: the browser and Windows voice typing may use Microsoft's or your browser's online service.

**Memory** lists what is believed, where it came from and since when. *Forget* deletes the statement, everything it replaced and its log entry; copies remain in existing backups until those are removed. Conversations are not stored; the log of changes keeps what was changed.
