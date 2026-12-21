---
name: Downloading a file from a site that wants an account
when: he asks for a file that lives on a site - a scan, a certificate, a document, a dataset
source: the free HSR0018 scan from Human Scan Repository (work done with him)
needs: open, download
updated: 2026-12-21T19:26:09Z
---

## Steps
1. Sign in first: the download is behind the session, and a direct file link without it returns a login page that looks like a broken download.
2. Open the page the file lives on with action=open. The observation lists the page's links and their marks; that is where the file link is found.
3. Download the link itself with action=download and the link's selector or mark id. A download with no selector and no mark has nothing to fetch and fails - do not retry it unchanged.
4. Read what the download reported: its own result already carries the file name, the size and the sha256, and the delivery engine has already put it where he can take it. Do not spend a step re-checking any of that with code.
5. Hand it to him with action=deliver on the files worker, giving the path the download reported.
6. Tell him what he got: the name, the size and the checksum, and where it is.

## Traps
- A download with neither a selector nor a mark id fetches nothing; open the page and use the link it lists.
- A download that is really the login page, or an error page saved as a file.
- Some sites rename what they serve, and some wrap it in a zip: check the format before handing it over.
- A file renamed to get past a chat app's filter arrives needing a rename back; check the extension before assuming it is broken.
- Never describe a file's contents unless it was downloaded and opened: a guessed body reads exactly like a real one.
- The download already reports the size and the checksum - running code to recompute them spends a hand-off on nothing.

## Done when
- the real file is in hand
- its size and checksum are known
- it has been delivered to him
