# tts-webm

WebM conversions of animated card art for Tabletop Simulator on Linux
(mp4 doesn't decode there, gif doesn't animate, webm does both).

Converted files live in `webm/`, named by a hash of the original URL.
They're produced by `webmify_daemon.py`, a local helper that the
Art Fixer button in TTS talks to: press CONVERT, it sends the table's
mp4/gif URLs to the daemon, the daemon converts + commits + pushes,
and the button rewrites the objects with the new webm URLs.
