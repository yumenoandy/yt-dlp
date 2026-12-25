# Running yt-dlp cheaply

- **Playlists:** always pass `--ignore-errors --skip-playlist-after-errors 5` with `--download-archive FILE`.
  Once YouTube answers `Sign in to confirm you're not a bot`, every later video in the run fails too.
  The limit counts all failures in the run, not consecutive ones; videos already in the archive do not count.
  After a bot check, stop and report it instead of restarting.
- **Format selection:** test it on one video before starting a playlist. Extract once, then iterate offline:

  ```sh
  python3 -m yt_dlp --skip-download --write-info-json -o '/tmp/probe.%(ext)s' URL
  python3 -m yt_dlp --load-info-json /tmp/probe.info.json --simulate -f 'FORMAT' --print format_id
  ```

- **Browser cookies:** `--cookies-from-browser` decrypts the whole cookie database on every launch.
  Try without cookies first. When cookies are needed, pass all URLs and player clients to one process
  (`--extractor-args "youtube:player_client=a,b,c"`) instead of launching once per client.
