# Ubuntu 22.04: background collection with the Windows database

This installs a small collector and a desktop control panel. It supports Ubuntu
22.04's stock Python 3.10; no Python upgrade, Node.js, model-training packages, web
server or running League client is needed. Windows keeps the draft-analysis UI
and model training. Both systems use the same existing match database.

## First time in Ubuntu

Keep a Linux-native clone in your Ubuntu home folder. The installer checks this;
the Windows drive holds the shared data, not Ubuntu's Python environment.

```bash
git clone https://github.com/Manouselis/lol-draft-win-predictor.git
cd lol-draft-win-predictor
bash Setup-Ubuntu.sh
```

Run setup as your normal desktop user. It asks for sudo only to install Ubuntu's
Python/Tk/drive support and enable network time. Python packages use an isolated
`.collector-venv/` with pinned dependencies. The collector itself runs as your
normal user, without sudo. Setup adds **League Draft Lab Collector** to the
application menu and enables a systemd user service for future sign-ins.

In the panel:

1. Open **Files**, mount your Windows drive, and unlock it there if necessary.
2. Click **Choose Windows database…**. Select the existing Windows repo's
   `data/matches.sqlite3`, usually below `Users/<your-user>/.../Desktop/lol-draft-win-predictor/`.
   The selected folder must be writable. The panel checks the database before
   saving the choice; it does not create a second empty database.
3. Click **Open Riot portal**, copy a valid development key, paste it into the
   masked field, then click **Validate key & start collecting**.

The panel remembers the choice. Region, queue, patch filters, target and ranked
seed tiers come from the shared database, including settings you saved in Windows.

## Every day

Collection starts in the background after Ubuntu sign-in. You can close the
panel, browser and terminal. To check counts, renew a key or pause downloads,
open **League Draft Lab Collector** from the application menu. There is also:

```bash
bash Collect-Ubuntu.sh          # open the control panel
bash Collect-Ubuntu.sh status   # safe counts and status; no key
bash Collect-Ubuntu.sh start
bash Collect-Ubuntu.sh stop
```

An expired key pauses collection. The service retries every five minutes; saving
a validated key in the panel restarts it immediately. Development keys still
expire after about 24 hours. CAPTCHA verification stays in Riot's portal.

The service remembers the Windows filesystem UUID and the database's path within
that filesystem. It can find the database after a mount-point change and asks the
existing UDisks service to mount the selected volume when permitted. If the drive
needs an unlock or permission prompt, mount it in **Files**, then click **Start
background**. It waits when the volume is missing or read-only and never creates
an empty database in an unmounted directory.

## Switching operating systems

The database, pending download IDs and anonymous discovery progress are shared;
GitHub does not store them. The next system resumes from the same SQLite file.
Use a normal shutdown so collection receives a stop signal and saves progress.
**Pause collection** is also available before switching. In Windows, double-click
**Collect.cmd** to resume.

Windows must fully release its data partition before Ubuntu writes to it. If
Ubuntu reports a hibernated/read-only volume, fully shut down Windows and disable
Windows Fast Startup for regular dual-boot use. The collector does not force a
mount, remove hibernation data, change encryption or edit `/etc/fstab`.

Each OS keeps its own private key profile. Ubuntu uses
`~/.local/state/LeagueDraftLab/.env` (or `$XDG_STATE_HOME/LeagueDraftLab/.env`), with
private folder/file permissions. Keys never enter the repo, service command,
desktop launcher, journal or match database. Regenerating a key can invalidate
the key saved in the other OS; paste the current valid key into that OS's setup
screen when needed.

Collection requires Ubuntu to be awake, online and running. It pauses during
sleep and stops at logout/shutdown; it resumes after your next Ubuntu sign-in.
Windows and Ubuntu do not collect simultaneously in a normal dual-boot session.
The strict 30-day analysis and 29-day training windows continue to apply. Ubuntu
collects only; the Windows app trains automatically once enough recent matches
are available.

## Maintenance

```bash
systemctl --user status league-draft-collector.service --no-pager
journalctl --user -u league-draft-collector.service -n 80 --no-pager
systemctl --user disable --now league-draft-collector.service  # disable sign-in startup
systemctl --user enable --now league-draft-collector.service   # re-enable it
```

To update, pause collection, run `git pull --ff-only`, and rerun
`bash Setup-Ubuntu.sh`. Open the panel and click **Start background**. Private
configuration and the shared database are preserved. No root/system service or
public network port is installed.

References: [Ubuntu 22.04's Python package](https://packages.ubuntu.com/jammy/python3),
[systemd 249 service behavior](https://www.freedesktop.org/software/systemd/man/249/systemd.service.html),
[UDisks filesystem mounting API](https://storaged.org/doc/udisks2-api/latest/gdbus-org.freedesktop.UDisks2.Filesystem.html).
