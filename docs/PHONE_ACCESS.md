# Reaching Appu from your phone

Appu's server listens only on `127.0.0.1:8000` (see `scripts/appu_service.py`). Nothing on the Wi-Fi or the
internet can reach it directly. The phone gets in through **Tailscale Serve**, which gives Appu an HTTPS address
that only devices signed in to your own tailnet can open.

```
phone (Tailscale app) --HTTPS, tailnet only--> laptop: tailscale serve --> http://127.0.0.1:8000 (Appu)
```

Why this method:

- **HTTPS with a real certificate.** Tailscale issues a Let's Encrypt certificate for `<laptop>.<tailnet>.ts.net`,
  so there are no browser warnings. The phone's microphone (Web Speech API) only works on HTTPS pages.
- **Not on the public internet.** Only devices in your tailnet can connect. No router ports are opened.
- **No change to Appu.** The server keeps binding to localhost only.

## Set up

1. Install Tailscale on the laptop and the phone, and sign in to the same account on both.
2. In the Tailscale admin console, under DNS, turn on **MagicDNS** and **HTTPS Certificates**.
3. On the laptop, run once (the setting persists across reboots):

   ```powershell
   tailscale serve --bg http://127.0.0.1:8000
   ```

4. Check it:

   ```powershell
   tailscale serve status
   # https://<laptop>.<tailnet>.ts.net (tailnet only)
   # |-- / proxy http://127.0.0.1:8000
   ```

5. On the phone, open `https://<laptop>.<tailnet>.ts.net`, enter your PIN, and add the page to the home screen.

To stop sharing: `tailscale serve reset`.

## Rules

- **Never use `tailscale funnel`.** Funnel publishes the page on the public internet, where the PIN would be
  the only protection.
- **Don't change the server to bind to `0.0.0.0`.** That exposes plain HTTP to everyone on the same Wi-Fi.
- **Login protection still applies.** After 5 wrong PINs the login locks for 15 minutes (longer on repeats).
  A correct PIN gives the phone a session token that lasts 7 days. The **Lock** button logs the device out.
- **A lost phone:** remove it from the tailnet in the Tailscale admin console. To log out every device, delete
  `database/sessions.json` and restart Appu. If you think the PIN leaked, change `APPU_PIN` in `.env` too.
