# Troubleshooting and known limits

[← rmsend](../README.md)

## Troubleshooting

| Problem | What to do |
|---|---|
| Not sure what's set up | `rmsend doctor` |
| `ModuleNotFoundError` after an update | `uv tool install --editable . --reinstall` in the clone |
| "not paired with the reMarkable cloud" | `rmsend setup` |
| Uploaded, but not on the device | wake the device and let it sync; check the folder (`/Inbox`, or `/Daily` for papers) and its sort order |
| An article fails with a site error (403, 530…) | the site blocks automated reading or needs a login; nothing to fix on your side |
| An article comes out empty or partial | the page builds its content with JavaScript: try `--full-page` |
| A sideways page "sent cropped" | a check failed for that page, so it was sent whole instead of cut wrong |
| Handwriting "not transcribed" | start llama-server, or set `model_start = "llama-server"` (`rmsend doctor` shows whether it's reachable), then `rmsend pull` again |
| A paper says "Not translated" | the local model (llama-server) wasn't running when it was made |
| "ran out of room before answering" | the model's answer was cut off; with a thinking model, a server that ignores the request not to think. Load a non-thinking model, or turn thinking off in the server's settings |
| A scheduled paper didn't come | `rmsend schedule status` (was the computer on? see the log). Linux: were you logged in? (`loginctl enable-linger $USER`) |
| Linux: `pandoc` fails on Typst output | your pandoc is older than 3.1.2; install the release `.deb` / tarball |
| "unknown setting" or "unknown source" | a typo in the config; the message names it |

## Known limits

- Linux support is tested in Docker (Ubuntu 24.04 on arm64: the test suite,
  sending, papers, and the schedule under real systemd), not yet on a Linux
  desktop with a device attached.
- Reflowed pages drop the PDF's links. Cropped pages keep web links.
- Full-width parts of a two-column paper (title block, wide figures) are scaled
  down to the column width. Pinch to zoom.
- Some sites block automated fetching or need a login; paid newsletters give
  only their free posts.
- Pages that build their content with JavaScript may extract poorly.
- The Move stores highlight colours only as numbers. rmsend's table
  (`HIGHLIGHT_HEX` in `rmdoc.py`) maps them, calibrated on a Move: 3 yellow,
  4 green, 5 pink, 14 blue, 15 orange, 16 gray. Unknown codes show as yellow.
- Red-pen editing works out marks from stroke shapes. It has been checked on
  one Move practice page (10/10); a different hand may need
  `rmsend edit --calibrate` to show what it misreads. Arrows, swapping words, case marks and
  new-paragraph marks aren't read yet: write the change in the margin instead.
