---
name: merlin-file-link
description: Give the user a clickable link to a file or folder of this machine (a PDF, an image, a page, a report, a screenshot, a build output) when they read you in Merlin's terminal. Use it every time you hand the user a local path to open, instead of a bare path or a path in backticks, which Merlin's terminal does not make clickable.
user-invocable: false
allowed-tools: Bash
---

# Clickable Links to Local Files

Merlin's terminal makes two things clickable:

- a link a program attached to the text (OSC 8) that points to a web address
  or to a `file://` of this machine: Merlin opens the file in its Files page;
- an `http://` or `https://` address written in the text.

A bare path written as text (`/home/me/report.pdf`, in backticks or not) is
never a link. A Markdown link is: Claude Code renders it with an attached link,
the same way it shows the name of a file it just edited.

## Default: a Markdown link to the local file

Write a Markdown link whose target is the file's absolute path as a `file://`
address:

```markdown
[report.pdf](file:///home/me/Documents/report.pdf)
```

The user clicks the name and Merlin opens the file in its Files page. A folder
works the same way and opens in the file browser. Spaces and other special
characters in the path are written percent-encoded (`%20`), or the link breaks.

## External link: the Files page address

Only when the user wants a link to send elsewhere or to open outside this
terminal, and Merlin has a cloud address, give the Files page address: the
dashboard's origin, then `/files`, then the percent-encoded absolute path.
Build it with:

```bash
python3 -c 'import sys,subprocess,urllib.parse as u; b=u.urlsplit(subprocess.run(["merlin","dashboard-url"],capture_output=True,text=True).stdout.strip()); print(b.scheme+"://"+b.netloc.rpartition("@")[2]+"/files"+u.quote(sys.argv[1]))' /home/me/Documents/report.pdf
```

The command drops the login credentials `merlin dashboard-url` may embed. The
person opening the link must be signed in to the dashboard.

## Keep the file

A file in a temporary folder (`/tmp`, a session scratchpad) can disappear
before the user opens it: put what they should keep in a durable folder first.
