# One-click install (Windows)

**Time:** about 10 minutes. **You need:** a Windows 10/11 PC and an internet connection.

## 1. Download

On the Kavach GitHub page, click the green **Code** button, then **Download ZIP**.
Right-click the ZIP, choose **Extract All…**, and put it somewhere easy, such as `Documents\Kavach`.

!!! tip "Using git?"
    `git clone <your repo URL>` works too. Use `git pull` later to update.

## 2. Install

Double-click **`install.bat`**. It will:

1. Install Python if you don't have it.
2. Create a private environment, so it changes nothing else on your PC.
3. Install everything Kavach needs.
4. Put a **Kavach** icon on your desktop.
5. Run a quick self-test.
6. Ask for your broker keys. They are stored **encrypted** in Windows Credential Manager.
7. Offer to run automatically (scans, exits, weekly AI update).

!!! info "Windows says 'Windows protected your PC'?"
    Click **More info**, then **Run anyway**. The script is plain text; you can open `scripts\install.ps1`
    in Notepad to read exactly what it does.

## 3. Start

Double-click **Kavach** on the desktop. You will see:

```
  1. Check my account
  2. What are world markets doing today?
  3. Find trades for today
  4. Which stocks have a proven edge?
  5. Analyse one stock
  6. Trades waiting for my approval
  7. Approve a trade
  8. Check open trades / close if needed
  9. My trade history
 10. Setup / change keys
  0. Exit
```

## Update to a new version

Download again (or `git pull`) into the **same folder** and double-click `install.bat` again.
Your keys, settings and trade history are kept.

## Uninstall

1. Remove the schedule: open PowerShell and run
   `Unregister-ScheduledTask -TaskName "Kavach-*" -Confirm:$false`
2. Delete the folder and the desktop icon.
3. Optional: in **Credential Manager → Windows Credentials**, delete the entries named `kavach-trading`.
