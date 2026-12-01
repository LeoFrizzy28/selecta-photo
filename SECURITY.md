# Security policy

## Supported versions

Only the **latest version** published on the Releases page and the `main` branch receive security
fixes.

## Reporting a vulnerability

**Do not open a public issue.** Use GitHub's private vulnerability reporting: the repository's
**Security** tab → **Report a vulnerability**, or directly
<https://github.com/LeoFrizzy28/selecta-photo/security/advisories/new>. Only the maintainers can
see the report.

If possible, include:

- the Selecta version (`selecta --version`) and your operating system;
- how you installed the app (executable, pipx, Docker, source);
- steps to reproduce the problem and its impact (for example: reading files outside the chosen
  folder, exposed API key, cross-site request accepted, server reachable from the network);
- a minimal proof of concept.

**Never send your API key, your `config.toml` or personal photos.** If you think your key has been
exposed, revoke it immediately on the provider's website.

What to expect: acknowledgement within 7 days, a first assessment within 30 days, and an update
when the fix is ready. We will publish an advisory (GitHub Security Advisory) crediting the
reporter, if they wish.

## Security model in brief

- The server listens only on `127.0.0.1`. A Host check protects against DNS rebinding and an
  Origin/`Sec-Fetch-Site` check against cross-site requests.
- The API key lives only in the `config.toml` of the user data folder, with restricted
  permissions. It never appears in logs, responses or error messages.
- Original files are never modified or sent: only reduced previews go to the providers
  ([docs/privacy.md](docs/privacy.md)).
- RAW files are read in a separate child process, with its own limits. **It is not a sandbox**: it
  has the same permissions as the app ([docs/raw.md](docs/raw.md)).
- No authentication: the app is designed for a single user on their own computer. Exposing it on
  a network (for example publishing the Docker port without `127.0.0.1:`) is not supported
  ([docs/distribution.md](docs/distribution.md#docker)).
- The executables are not signed: download them only from this repository's Releases page
  (`github.com/LeoFrizzy28/selecta-photo`) and verify them with `SHA256SUMS`.

## Known limitations

- The local server listens only on `127.0.0.1` but **does not authenticate its callers**. On a
  computer shared with other people, another local user can reach it while it runs and use
  Selecta **as you, on any folder you can read**:
  - browse your folders, create sessions and see the previews of any of your photos;
  - export selections and write XMP files in your photo folders;
  - delete your sessions;
  - start an AI evaluation that uses your paid API key;
  - add or remove the applications menu entry, or close the app.

  The API key itself is never exposed by any API.
- **Do not use Selecta on shared machines** (several user accounts logged in at the same time,
  for example over SSH).
- A per-instance access token is planned for a future version.
- On Linux, the applications menu entry is refused if the executable is in `/tmp` or in another
  folder that other users can write to: extract Selecta in a folder of your home
  ([docs/privacy.md](docs/privacy.md#the-applications-menu-entry)).
