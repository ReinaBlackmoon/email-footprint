# Email footprint

Local scanner for one Gmail inbox. It reads every message in All Mail, Spam, and Trash, including mail you have already opened, then writes a list of accounts, logins, subscriptions, orders, and applications.

It does not mark mail as read. It does not delete anything. It does not use remote control.

The list is written only after every message has been read. Stop with Ctrl+C and run the same command again to continue.

## One-time Gmail setup

The normal Gmail password will not work. Google requires an app password.

1. Turn on IMAP. Open https://mail.google.com/mail/u/0/#settings/fwdandpop  
   Forwarding and POP/IMAP → Enable IMAP → Save Changes.
2. Turn on 2-Step Verification if it is off: https://myaccount.google.com/signinoptions/two-step-verification
3. Create an app password named `email-footprint`: https://myaccount.google.com/apppasswords  
   Copy the 16-character password.

If the app-password page is missing, finish step 2 and open it again. A work account or an Advanced Protection account can block app passwords.

## Run

In a terminal, from this folder:

```
py scan.py --check
py scan.py
```

`--check` only counts the folders. `py scan.py` reads them.

When asked, type the Gmail address and the app password. The password is hidden. It is saved in `%USERPROFILE%\.email-footprint\secrets.json` so a stopped scan can continue. Do not paste the app password into chat.

A mailbox of about 30,000 messages often takes under an hour, sometimes longer. Leave the window open. Progress is printed as it goes.

## The list

After the read finishes, the files are under `report\<account>\`:

- `footprint.md` — the detailed list, with evidence and sample subjects
- `services.csv` — the same organizations in a spreadsheet
- `personal-contacts.csv` — people, not websites
- `addresses.csv` — other addresses seen in the mail

`py scan.py --partial-report` writes a list from whatever has been read so far. The normal command waits until the mailbox is finished.

## Another inbox

```
py scan.py --forget-login
py scan.py
```

Each address gets its own folder. To read the same inbox again from the start:

```
py scan.py --reset
```

## When you are done

1. Revoke the app password at https://myaccount.google.com/apppasswords
2. Run `py scan.py --forget-login`

`templates/deletion-request.txt` is a short message you can send to a company. Close other accounts before deleting this Gmail account, because they will send the confirmation here.

## What the read includes

Every message is opened. Headers are read in full. The text of each message is read up to 64KB, which covers a normal email. Attachments are not opened. Links and one-time codes are removed from the subjects that are saved.

Mail that never reached this inbox, and copies a company already stored, will not appear.
