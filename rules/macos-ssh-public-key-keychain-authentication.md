---
id: macos-ssh-public-key-keychain-authentication
applies_when:
  - an agent uses SSH public-key authentication on macOS
  - an agent uses Git over SSH on macOS and the remote requires public-key authentication
  - an SSH or Git operation on macOS fails because no public-key identity is available to the SSH agent
enforcement: mandatory
load: conditional
requires: []
---

# macOS SSH Public-Key Keychain Authentication

## Purpose

Load configured SSH identities through the macOS SSH agent and Apple Keychain without exposing or scripting passphrases.

## Must

- Resolve effective SSH identity files from current SSH configuration and check `ssh-add -l` before retrying authentication.
- Attempt non-interactive `ssh-add --apple-load-keychain <configured-key>` on macOS when the configured identity is missing.
- When Apple Keychain has no stored passphrase for that key, stop the authenticated operation and ask the user to run `ssh-add --apple-use-keychain <configured-key>` interactively.
- Preserve separate explicit authorization for the remote SSH or Git operation itself.

## Must Not

- Read, print, copy, summarize, or pass a private-key passphrase via arguments, environment variables, shell input, logs, chat, clipboard, or temporary files.
- Create an AskPass script, Expect script, or other passphrase-injection workaround.
- Replace the configured identity, alter SSH configuration, or generate a new key without explicit authorization.
- Treat key loading as permission for a remote mutation.
