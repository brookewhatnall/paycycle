# Security

## What Paycycle protects and what it does not

Paycycle has **no login and no user accounts**. Anyone who can open a connection to its port can read and change your budget.

- By default `paycycle serve` listens on `127.0.0.1` only, so only programs on your own computer can reach it.
- To use it from another device, put it behind something that does authentication: a VPN, or a reverse proxy with a login. Add the host name you use to `PAYCYCLE_ALLOWED_HOSTS`, and make the proxy pass the original `Host` header through.
- Do not expose it directly to the internet or to a shared network.

The standalone server does defend against attacks that come through your own browser:

- requests for host names that are not loopback or listed in `PAYCYCLE_ALLOWED_HOSTS` get 421 (DNS rebinding),
- write requests (`POST`, `PUT`, `PATCH`, `DELETE`) whose `Origin` or `Referer` names another site get 403 (cross-site request forgery),
- every response carries a strict Content Security Policy, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff` and `Referrer-Policy: no-referrer`,
- category logos are checked by content and only PNG, JPEG and WebP are accepted.

The database and its folder are created readable by your user only. Backups are written next to the database in `backups/`.

If you embed the API router (`paycycle.api.router`) in another app, that app must provide authentication and the cross-origin check. The router has neither.

`paycycle serve-demo` binds to loopback and generates a temporary database. It cannot import a bank statement and does not use your configured database. The optional [agent skill](INSTALL.md) reads only the database selected by `PAYCYCLE_DB`. Its results may reach the agent's model provider.

## Reporting a vulnerability

Please report security problems privately through the repository's security advisory form ("Report a vulnerability" on the Security tab) rather than in a public issue. Include the version, how to reproduce it, and what an attacker could do. You should get a reply within a week.

Never attach a real bank statement to a report. Use made-up data.
